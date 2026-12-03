"""Resolve adapter observations without changing canonical IDs or source records."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote, unquote

from sqlglot import exp

from impactanalyser.core.identifiers import (
    oracle_identifier,
    postgres_identifier,
    postgres_object_id,
)
from impactanalyser.core.models import (
    AdapterResult,
    Certainty,
    DependencyEdge,
    DependencyNode,
    SymbolReference,
    UnknownBoundary,
)
from impactanalyser.core.sql_source import identifier, relation, sql_statements


@dataclass(frozen=True)
class LinkResult:
    edges: tuple[DependencyEdge, ...]
    unresolved: tuple[SymbolReference, ...]


@dataclass(frozen=True)
class LinkDiagnostic:
    reason: str
    reference: SymbolReference
    candidates: tuple[str, ...]


@dataclass(frozen=True)
class LinkedSnapshot:
    nodes: tuple[DependencyNode, ...]
    edges: tuple[DependencyEdge, ...]
    diagnostics: tuple[LinkDiagnostic, ...]
    boundaries: tuple[UnknownBoundary, ...]


def _scope(file: str) -> str:
    parts = PurePosixPath(file).parts
    if "src" in parts[:-1]:
        return "/".join(parts[: parts.index("src")])
    if len(parts) >= 3 and parts[0] in {"apps", "services", "packages"}:
        return "/".join(parts[:2])
    return ""


def _canonical(node: DependencyNode) -> str:
    return str(node.metadata.get("canonical_id", node.id))


def _project(nodes: list[DependencyNode], file: str) -> list[DependencyNode]:
    if len(nodes) < 2:
        return nodes
    return [n for n in nodes if _scope(n.source_file) == _scope(file)] or nodes


class _Index:
    def __init__(self, nodes: Iterable[DependencyNode]) -> None:
        self.names: dict[str, list[DependencyNode]] = defaultdict(list)
        self.ids: dict[str, list[DependencyNode]] = defaultdict(list)
        self.python: dict[str, list[DependencyNode]] = defaultdict(list)
        for n in nodes:
            canonical = _canonical(n)
            self.ids[canonical].append(n)
            self.names[n.name].append(n)
            if canonical.startswith("py://") and n.node_type in {"module", "class", "function"}:
                module, _, name = unquote(canonical[5:]).partition(":")
                self.python[module if name == "<module>" else f"{module}.{name}"].append(n)

    def relations(self, symbol: str, dialect: str, namespace: str | None) -> list[DependencyNode]:
        return [
            n
            for n in self.names.get(symbol, [])
            if _canonical(n).startswith(dialect + "://")
            and n.node_type in {"table", "view", "synonym"}
            and (namespace is None or _canonical(n).rsplit("/", 1)[0] == namespace)
        ]

    def columns(self, symbol: str, namespace: str) -> list[DependencyNode]:
        return [
            n
            for n in self.names.get(symbol, [])
            if n.node_type == "column" and _canonical(n).rsplit("/column/", 1)[0] == namespace
        ]


def _parts(raw: str, dialect: str) -> list[str]:
    parsed = list(sql_statements("SELECT " + raw, dialect))
    if len(parsed) != 1 or not isinstance(parsed[0][2], exp.Select):
        return []
    select = parsed[0][2]
    expr = select.expressions[0] if len(select.expressions) == 1 else None
    if not isinstance(expr, exp.Column):
        return []
    fold = oracle_identifier if dialect == "oracle" else postgres_identifier
    return [fold(name, quoted=q) for name, q in map(identifier, expr.parts)]


def _qualified(index: _Index, raw: str, kind: str, dialect: str) -> list[DependencyNode]:
    parts = _parts(raw, "oracle" if dialect == "oracle" else "postgres")
    if kind == "column" and len(parts) >= 2:
        column = parts.pop()
    elif kind == "column":
        return []
    else:
        column = None
    if len(parts) not in (1, 2):
        return []
    namespace = (
        f"{dialect}://" + "/".join(quote(p, safe="._-$:{}") for p in parts)
        if len(parts) == 2
        else None
    )
    relations = index.relations(parts[-1], dialect, namespace)
    if column is None or len(relations) != 1:
        return relations
    return index.columns(column, _canonical(relations[0]).rsplit("/", 1)[0])


def _embedded(ref: SymbolReference) -> list[SymbolReference]:
    """Expand only a simple single-relation SELECT. Scope and binding are explicit."""
    parsed = list(sql_statements(ref.symbol, "postgres"))
    if len(parsed) != 1 or not isinstance(parsed[0][2], exp.Select):
        return []
    stmt = parsed[0][2]
    source = stmt.args.get("from_")
    if not isinstance(source, exp.From) or not isinstance(source.this, exp.Table):
        return []
    table = source.this
    if table.catalog or any(
        key not in {"expressions", "from_"} and value for key, value in stmt.args.items()
    ):
        return []
    schema, sq, name, nq = relation(table)
    if not name or not all(isinstance(c, exp.Column) for c in stmt.expressions):
        return []
    namespace = (
        postgres_object_id(schema, name, quoted=(sq, nq)).rsplit("/", 1)[0] if schema else None
    )
    table_name = postgres_identifier(name, quoted=nq)
    alias = table.args.get("alias")
    if isinstance(alias, exp.TableAlias) and alias.args.get("columns"):
        return []
    alias_name, alias_quoted = (
        identifier(alias.this) if isinstance(alias, exp.TableAlias) else (name, nq)
    )
    visible_name = postgres_identifier(alias_name, quoted=alias_quoted)
    targets = [(table_name, "table")]
    for c in stmt.expressions:
        column, cq = identifier(c.this)
        qualifier, quoted = identifier(c.args.get("table"))
        if (
            not column
            or c.db
            or c.catalog
            or (qualifier and postgres_identifier(qualifier, quoted=quoted) != visible_name)
        ):
            return []
        targets.append((postgres_identifier(column, quoted=cq), "column"))
    # This rule attests to literal syntax, not the runtime type of the cursor.
    direct = ref.evidence[0].rule_id == "python.embedded_sql" and bool(schema)
    certainty = Certainty.CONFIRMED if direct else ref.certainty
    return [
        ref.model_copy(
            update={
                "symbol": symbol,
                "expected_types": [kind],
                "qualifier": table_name,
                "namespace_hint": namespace,
                "certainty": certainty,
                "confidence": 1.0 if direct else ref.confidence,
                "evidence": [
                    e.model_copy(update={"rule_id": "link.literal_select", "certainty": certainty})
                    for e in ref.evidence
                ],
            }
        )
        for symbol, kind in targets
    ]


def _candidates(
    index: _Index, ref: SymbolReference, peers: list[SymbolReference], remote: bool
) -> list[DependencyNode]:
    evidence = ref.evidence[0]
    rule = evidence.rule_id
    kind = next(iter(ref.expected_types), "")
    if rule == "link.literal_select" or evidence.adapter == "postgres":
        if kind == "table":
            return index.relations(ref.symbol, "pg", ref.namespace_hint)
        if kind == "column":
            if ref.namespace_hint:
                relation_name = unquote(ref.namespace_hint.rsplit("/", 1)[-1])
                relations = index.relations(relation_name, "pg", ref.namespace_hint)
                if len(relations) != 1:
                    return relations
                return index.columns(ref.symbol, ref.namespace_hint)
            tables = [r for r in peers if r.expected_types == ["table"]]
            # Scope information does not survive an arbitrary multi-relation adapter query.
            if rule == "link.literal_select":
                relations = index.relations(ref.qualifier or "", "pg", None)
            elif len(tables) == 1 and ref.qualifier in (None, tables[0].symbol):
                relations = index.relations(tables[0].symbol, "pg", tables[0].namespace_hint)
            else:
                return []
            if len(relations) != 1:
                return relations
            return index.columns(ref.symbol, _canonical(relations[0]).rsplit("/", 1)[0])
    if rule in {"oracle.synonym", "oracle.anchor", "oracle.view_relation"}:
        if remote:
            return []
        if rule == "oracle.synonym" and len(_parts(ref.symbol, "oracle")) == 1:
            # An unqualified synonym target depends on the deployment session.
            return []
        return _qualified(index, ref.symbol, kind, "oracle")
    if rule in {"python.orm_column", "python.orm_table", "python.foreign_key"}:
        return [
            n for dialect in ("pg", "oracle") for n in _qualified(index, ref.symbol, kind, dialect)
        ]
    if rule in {"python.import", "python.from_import"}:
        symbol = ref.symbol
        if symbol.startswith("."):
            level = len(symbol) - len(symbol.lstrip("."))
            module = unquote(ref.source_id.removeprefix("py://").partition(":")[0])
            package = (
                module.split(".")
                if PurePosixPath(evidence.file).name == "__init__.py"
                else module.split(".")[:-1]
            )
            if level > len(package):
                return []
            symbol = ".".join([*package[: len(package) - level + 1], symbol[level:]])
        return _project(index.python.get(symbol, []), evidence.file)
    if rule == "openapi.ref":
        name = (
            ref.symbol.removeprefix("#/components/schemas/").replace("~1", "/").replace("~0", "~")
        )
        return [
            n
            for n in index.ids.get("api://schema/" + quote(name, safe=""), [])
            if n.source_file == evidence.file
        ]
    if rule == "python.http_call" and not ref.qualifier:
        return _project(index.ids.get(ref.symbol, []), evidence.file)
    return []


def _resolve(
    index: _Index,
    ref: SymbolReference,
    peers: list[SymbolReference],
    remote: bool,
    edges: list[DependencyEdge],
    diagnostics: list[LinkDiagnostic],
) -> None:
    candidates = _candidates(index, ref, peers, remote)
    if len(candidates) != 1 or candidates[0].id == ref.source_id:
        diagnostics.append(
            LinkDiagnostic(
                "ambiguous" if len(candidates) > 1 else "unresolved",
                ref,
                tuple(sorted(n.id for n in candidates)),
            )
        )
        return
    edges.append(
        DependencyEdge(
            source_id=ref.source_id,
            target_id=candidates[0].id,
            relationship="references",
            certainty=ref.certainty,
            confidence=ref.confidence,
            evidence=ref.evidence,
        )
    )


def link_adapters(results: Iterable[AdapterResult]) -> LinkedSnapshot:
    """Return a deterministic occurrence graph with consumer-to-target dependency edges."""
    items = list(results)
    counts = Counter(n.id for item in items for n in item.nodes)
    nodes = []
    edges: list[DependencyEdge] = []
    refs: list[tuple[SymbolReference, list[SymbolReference], bool]] = []
    boundaries = []
    for item in items:
        ids = {}
        for n in item.nodes:
            graph_id = (
                n.id if counts[n.id] == 1 else f"{n.id}#source={quote(n.source_file, safe='')}"
            )
            ids[n.id] = graph_id
            nodes.append(
                n.model_copy(
                    update={"id": graph_id, "metadata": {**n.metadata, "canonical_id": n.id}}
                )
            )
        edges.extend(
            e.model_copy(update={"source_id": ids[e.source_id], "target_id": ids[e.target_id]})
            for e in item.edges
        )
        boundaries.extend(item.boundaries)
        remote = any(b.evidence[0].rule_id == "oracle.database_link" for b in item.boundaries)
        groups: dict[str, list[SymbolReference]] = defaultdict(list)
        for ref in item.references:
            groups[ref.source_id].append(ref)
        for ref in item.references:
            ref_scoped = ref.model_copy(update={"source_id": ids[ref.source_id]})
            expanded = _embedded(ref_scoped) if ref.expected_types == ["sql_statement"] else []
            refs.extend((r, groups[ref.source_id], remote) for r in expanded or [ref_scoped])
    index = _Index(nodes)
    diagnostics: list[LinkDiagnostic] = []
    for ref, peers, remote in refs:
        _resolve(index, ref, peers, remote, edges, diagnostics)
    return LinkedSnapshot(
        tuple(sorted(nodes, key=lambda n: n.id)),
        tuple(sorted(edges, key=lambda e: e.model_dump_json())),
        tuple(sorted(diagnostics, key=lambda d: d.reference.model_dump_json())),
        tuple(sorted(boundaries, key=lambda b: b.model_dump_json())),
    )


def resolve_symbols(nodes: list[DependencyNode], references: list[SymbolReference]) -> LinkResult:
    """Compatibility entry point for standalone, already-normalized symbolic observations."""
    index = _Index(nodes)
    edges = []
    unresolved = []
    for ref in sorted(references, key=lambda r: r.model_dump_json()):
        candidates = [
            n
            for n in index.names.get(ref.symbol, [])
            if n.id != ref.source_id
            and (not ref.expected_types or n.node_type in ref.expected_types)
            and (
                not ref.namespace_hint
                or n.id == ref.namespace_hint
                or n.id.startswith(ref.namespace_hint.rstrip("/") + "/")
            )
        ]
        if len(candidates) != 1 or ref.source_id not in index.ids or not ref.evidence:
            unresolved.append(ref)
        else:
            edges.append(
                DependencyEdge(
                    source_id=ref.source_id,
                    target_id=candidates[0].id,
                    relationship="references",
                    certainty=ref.certainty,
                    confidence=ref.confidence,
                    evidence=ref.evidence,
                )
            )
    return LinkResult(tuple(edges), tuple(unresolved))
