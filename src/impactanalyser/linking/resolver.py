"""Resolve adapter observations without changing canonical IDs or source records."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote, unquote

from sqlglot import exp

from impactanalyser.core.identifiers import (
    database_identifier,
    database_object_id,
    oracle_qualified_name,
)
from impactanalyser.core.models import (
    AdapterResult,
    Certainty,
    DependencyEdge,
    DependencyNode,
    SymbolReference,
    UnknownBoundary,
)
from impactanalyser.core.positional_signature import PositionalSignature, java_call_rank
from impactanalyser.core.sql_access import DML, READ, mutation
from impactanalyser.core.sql_source import (
    SQL_DIALECTS,
    identifier,
    line_at,
    polyglot_boundary,
    relation,
    sql_statements,
)

_SQL_BY_SCHEME = {"pg": "postgres", "oracle": "oracle", "mysql": "mysql", "tsql": "tsql"}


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
        self.files: dict[str, list[DependencyNode]] = defaultdict(list)
        self.ids: dict[str, list[DependencyNode]] = defaultdict(list)
        self.operations: list[DependencyNode] = []
        self.python: dict[str, list[DependencyNode]] = defaultdict(list)
        self.oracle_callables: dict[tuple[str, ...], list[DependencyNode]] = defaultdict(list)
        self.oracle_packages: set[tuple[str, ...]] = set()
        self.sql_schemes: set[str] = set()
        self.python_roots: set[str] = set()
        for n in nodes:
            canonical = _canonical(n)
            self.ids[canonical].append(n)
            if n.node_type in {"table", "view", "synonym"}:
                self.sql_schemes.add(canonical.partition("://")[0])
            self.names[n.name].append(n)
            self.files[n.source_file].append(n)
            if n.node_type == "operation" and canonical.startswith("api://"):
                self.operations.append(n)
            if canonical.startswith("py://") and n.node_type in {"module", "class", "function"}:
                module, _, name = unquote(canonical[5:]).partition(":")
                self.python_roots.add(module.split(".")[0])
                self.python[module if name == "<module>" else f"{module}.{name}"].append(n)
            if n.metadata.get("oracle_callable") and n.node_type != "trigger":
                self.oracle_callables[tuple(n.metadata["oracle_callable"])].append(n)
            if n.node_type == "package" and canonical.startswith("oracle://"):
                self.oracle_packages.add(tuple(map(unquote, canonical[9:].split("/")[:2])))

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
    return [database_identifier(name, dialect, quoted=q) for name, q in map(identifier, expr.parts)]


def _qualified(index: _Index, raw: str, kind: str, dialect: str) -> list[DependencyNode]:
    parts = _parts(raw, _SQL_BY_SCHEME[dialect])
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


_Binding = tuple[str, str | None, exp.Table]


def _sql_scope(
    source: str,
    dialect: str,
) -> tuple[int, exp.Expression, dict[str, _Binding]] | None:
    parsed = list(sql_statements(source, dialect))
    if len(parsed) != 1:
        return None
    line, _, statement = parsed[0]
    if not isinstance(statement, (exp.Select, *DML)) or any(
        statement.find_all(exp.Subquery, exp.CTE, exp.SetOperation)
    ):
        return None
    if polyglot_boundary(dialect, source, statement):
        return None
    tables = list(statement.find_all(exp.Table))
    if not tables:
        return None
    bindings: dict[str, _Binding] = {}
    for table in tables:
        schema, sq, name, nq = relation(table)
        if not name or table.catalog or "@" in table.sql():
            return None
        namespace = (
            database_object_id(dialect, schema, name, quoted=(sq, nq)).rsplit("/", 1)[0]
            if schema
            else None
        )
        alias = table.args.get("alias")
        if isinstance(alias, exp.TableAlias) and alias.args.get("columns"):
            return None
        alias_name, aq = identifier(alias.this) if isinstance(alias, exp.TableAlias) else (name, nq)
        visible = database_identifier(alias_name, dialect, quoted=aq)
        if visible in bindings:
            return None
        bindings[visible] = (database_identifier(name, dialect, quoted=nq), namespace, table)
    return line, statement, bindings


def _embedded(ref: SymbolReference, index: _Index) -> tuple[list[SymbolReference], bool]:
    """Bind SELECT projections and filters within one explicit table/alias scope."""
    source = re.sub(r"%\([A-Za-z_][A-Za-z_0-9]*\)s", "?", ref.symbol)
    hint = ref.metadata.get("dialect")
    options = {
        scheme: _sql_scope(source, sql_dialect)
        for scheme, sql_dialect in _SQL_BY_SCHEME.items()
        if (
            hint in {scheme, sql_dialect}
            if hint in SQL_DIALECTS or hint == "pg"
            else scheme in {"pg", "oracle"} or scheme in index.sql_schemes
        )
    }
    candidates = [
        (dialect, parsed)
        for dialect, parsed in options.items()
        if parsed is not None
        and any(
            namespace is not None and index.relations(name, dialect, namespace)
            for name, namespace, _ in parsed[2].values()
        )
    ]
    if len(candidates) > 1:
        return [], True
    if candidates:
        dialect, parsed = candidates[0]
    elif (pg := options.get("pg")) is not None:
        dialect, parsed = "pg", pg
    elif len(options) == 1 and (only := next(iter(options.values()))) is not None:
        dialect, parsed = next(iter(options)), only
    else:
        return [], True
    statement_line, statement, bindings = parsed

    def fold(value: str, *, quoted: bool = False) -> str:
        return database_identifier(value, dialect, quoted=quoted)

    write = mutation(statement, _SQL_BY_SCHEME[dialect])
    if write and not ref.metadata.get("write_context"):
        return [], False  # A literal defined or constructed without execution is inert.
    if not write and not isinstance(statement, exp.Select):
        return [], True
    read_access = READ if ref.metadata.get("write_context") else {}
    observations: list[tuple[str, str, str | None, str, exp.Expression, dict[str, object]]] = [
        (
            name,
            "table",
            namespace,
            name,
            node,
            write.access() if write and node is write.target else read_access,
        )
        for name, namespace, node in bindings.values()
    ]
    written_columns = {id(column) for column in write.columns} if write else set()
    if write:
        table, namespace, _ = next(
            binding for binding in bindings.values() if binding[2] is write.target
        )
        for column in write.columns:
            name, quoted = identifier(column.this if isinstance(column, exp.Column) else column)
            if name:
                observations.append(
                    (fold(name, quoted=quoted), "column", namespace, table, column, write.access())
                )
    aliases = {
        fold(name, quoted=quoted)
        for projection in statement.expressions
        if isinstance(projection, exp.Alias)
        for name, quoted in [identifier(projection.args.get("alias"))]
    }
    incomplete = False
    for column in statement.find_all(exp.Column):
        if id(column) in written_columns:
            continue
        name, quoted = identifier(column.this)
        qualifier, qq = identifier(column.args.get("table"))
        if not name or column.catalog or column.db:
            incomplete = True
            continue
        if (
            not qualifier
            and fold(name, quoted=quoted) in aliases
            and column.find_ancestor(exp.Order, exp.Group) is not None
        ):
            continue
        visible = fold(qualifier, quoted=qq)
        if qualifier and visible not in bindings:
            incomplete = True
            continue
        if not qualifier and len(bindings) != 1:
            incomplete = True
            continue
        table, namespace, _ = bindings[visible] if qualifier else next(iter(bindings.values()))
        observations.append(
            (fold(name, quoted=quoted), "column", namespace, table, column, read_access)
        )
    result = []
    evidence = ref.evidence[0]
    lines = ref.symbol.split("\n")
    for symbol, kind, namespace, qualifier, location, access in observations:
        certainty = (
            Certainty.INFERRED if ref.metadata.get("heuristic_sql_receiver")
            else Certainty.CONFIRMED if namespace is not None else ref.certainty
        )
        offset = line_at(location, statement_line) - 1
        # The adapter only supplies a line map for physically contiguous literal text.
        exact = ref.qualifier == "literal_lines" and 0 <= offset < len(lines)
        result.append(
            ref.model_copy(
                update={
                    "symbol": symbol,
                    "expected_types": [kind],
                    "qualifier": qualifier,
                    "namespace_hint": namespace,
                    "certainty": certainty,
                    "confidence": 1.0 if certainty == Certainty.CONFIRMED else ref.confidence,
                    "metadata": {**ref.metadata, **access, "embedded_dialect": dialect},
                    "evidence": [
                        evidence.model_copy(
                            update={
                                "line": (evidence.line or 1) + (offset if exact else 0),
                                "snippet": lines[offset][:500]
                                if exact and len(lines) > 1
                                else evidence.snippet,
                                "rule_id": (
                                    "link.oracle_dml" if dialect == "oracle" else "link.literal_dml"
                                )
                                if write
                                else (
                                    "link.oracle_select"
                                    if dialect == "oracle"
                                    else "link.literal_select"
                                ),
                                "certainty": certainty,
                            }
                        )
                    ],
                }
            )
        )
    return result, incomplete


def _ml_candidates(
    index: _Index,
    ref: SymbolReference,
    kind: str,
    peers: list[SymbolReference],
) -> list[DependencyNode]:
    file = ref.evidence[0].file.partition("#cell-")[0]
    if kind == "ml_column":
        provenance = []
        location = ref.metadata.get("sql_call_line")
        for peer in peers:
            if (
                location is None
                or peer.expected_types != ["sql_statement"]
                or peer.metadata.get("sql_call_line") != location
            ):
                continue
            expanded, _ = _embedded(peer, index)
            for bound in expanded:
                if bound.expected_types == ["column"] and bound.symbol == ref.symbol:
                    provenance.extend(_candidates(index, bound, [], False))
        columns = {node.id: node for node in provenance if node.node_type == "column"}
        if columns:
            return list(columns.values())
        if location is not None:
            return []
        features = [
            node
            for node in index.names.get(ref.symbol, [])
            if node.node_type == "ml_feature"
            and (not ref.qualifier or node.metadata.get("feature_view") == ref.qualifier)
        ]
        if features or ref.qualifier:
            return _project(features, file)
        return [
            node
            for node in index.names.get(ref.symbol, [])
            if node.node_type == "column" and node.id.startswith(("pg://", "oracle://"))
        ]
    if kind == "ml_feature_list":
        module, _, name = ref.symbol.rpartition(".")
        candidates = [
            node
            for node in index.names.get(name, [])
            if node.node_type == kind and (not module or node.metadata.get("module") == module)
        ]
        local = [node for node in candidates if node.source_file == file]
        return local or _project(candidates, file)
    if kind in {"ml_training_script", "ml_serving_script"}:
        path = PurePosixPath(ref.symbol)
        if path.is_absolute() or ".." in path.parts:
            return []
        parent = PurePosixPath(file).parent
        paths = {path.as_posix(), (parent / path).as_posix()}
        if parent.name in {"config", "configs"}:
            paths.add((parent.parent / path).as_posix())
        return [
            node
            for possible in sorted(paths)
            for node in index.files.get(possible, [])
            if node.node_type == "module" and node.id.startswith("py://")
        ]
    if kind == "ml_serving_endpoint":
        return _project(
            [node for node in index.names.get(ref.symbol, []) if node.node_type == "operation"],
            file,
        )
    return _project(
        [node for node in index.names.get(ref.symbol, []) if node.node_type == kind],
        file,
    )


def _ecma_candidates(index: _Index, ref: SymbolReference, kind: str) -> list[DependencyNode]:
    if kind in {"ecma_callable", "ecma_import"}:
        path = ref.metadata.get("module_path")
        if not path:
            return [
                item for item in index.ids.get(ref.symbol, []) if item.metadata.get("ecma_callable")
            ]
        extensions = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
        candidates = index.files.get(path, [])
        if not candidates:
            stem = str(PurePosixPath(path).with_suffix("")) if path.endswith(extensions) else path
            candidates = [
                item
                for filename in (stem + ext for ext in extensions)
                for item in index.files.get(filename, [])
            ]
        if not candidates and not path.endswith(extensions):
            candidates = [
                item for ext in extensions for item in index.files.get(path + "/index" + ext, [])
            ]
        if exported_receiver := ref.metadata.get("exported_receiver"):
            classes = [
                item for item in candidates
                if item.node_type == "class"
                and exported_receiver in item.metadata.get("exports", ())
            ]
            return [
                item for owner in classes for item in candidates
                if item.source_file == owner.source_file
                and item.metadata.get("ecma_callable")
                and item.metadata.get("qualified_name")
                == f"{owner.metadata['qualified_name']}.{ref.symbol}"
            ]
        return [
            item for item in candidates
            if (
                item.node_type == "module" and ref.symbol == "*" and kind == "ecma_import"
                or item.metadata.get("ecma_callable")
                and ref.symbol in item.metadata.get("exports", ())
            )
        ]
    if kind in {"ecma_operation", "ecma_response_property"}:
        method = ref.metadata.get("method")
        path = ref.metadata.get("path", ref.symbol)
        path_parts = path.split("/")
        operations = []
        for operation in index.operations:
            verb, _, route = _canonical(operation)[6:].partition(":")
            route_parts = route.split("/")
            if verb == method and len(route_parts) == len(path_parts) and all(
                actual == expected or expected.startswith("{") and expected.endswith("}")
                for actual, expected in zip(path_parts, route_parts, strict=True)
            ):
                operations.append(operation)
        exact = [item for item in operations if _canonical(item).partition(":")[2] == path]
        operations = exact or operations
        documented = [item for item in operations if item.evidence[0].adapter == "openapi"]
        if documented and len({_canonical(item) for item in operations}) == 1:
            operations = documented
        if kind == "ecma_operation":
            return _project(operations, ref.evidence[0].file)
        properties: dict[str, DependencyNode] = {}
        for operation in operations:
            for schema in operation.metadata.get("response_schemas", ()):
                name = schema.replace("~1", "/").replace("~0", "~")
                prop = quote(ref.symbol, safe="")
                identity = f"api://schema/{quote(name, safe='')}/property/{prop}"
                properties.update(
                    (item.id, item) for item in index.ids.get(identity, [])
                    if item.source_file == operation.source_file
                )
        return list(properties.values())
    return []


def _candidates(
    index: _Index, ref: SymbolReference, peers: list[SymbolReference], remote: bool
) -> list[DependencyNode]:
    evidence = ref.evidence[0]
    rule = evidence.rule_id
    kind = ref.expected_types[0] if ref.expected_types else ""
    if kind.startswith("ecma_"):
        return _ecma_candidates(index, ref, kind)
    if kind == "java_type":
        return [node for node in index.ids.get(ref.symbol, []) if node.metadata.get("java_type")]
    if kind == "java_callable":
        owner, _, method = ref.symbol.removeprefix("java://").partition("#")
        matches = _project([
            node for node in index.names.get(unquote(method), [])
            if node.metadata.get("java_callable")
            and node.metadata.get("java_owner") == unquote(owner)
        ], evidence.file)
        if len(matches) <= 1:
            return matches
        ranked = [
            (rank, node) for node in matches
            if (rank := _java_rank(node, ref)) is not None
        ]
        if not ranked:
            return matches
        best = min(rank for rank, _ in ranked)
        return [node for rank, node in ranked if rank == best]
    if rule in {"ecma.orm_table", "ecma.orm_column", "java.orm_table", "java.orm_column"}:
        return [
            n for dialect in _SQL_BY_SCHEME for n in _qualified(index, ref.symbol, kind, dialect)
        ]
    if kind.startswith("ml_"):
        return _ml_candidates(index, ref, kind, peers)
    if rule == "ml.database_source":
        return [
            node
            for dialect in ("pg", "oracle")
            for node in _qualified(index, ref.symbol, kind, dialect)
        ]
    if kind == "python_callable":
        return _project(
            [n for n in index.python.get(ref.symbol, []) if n.node_type in {"function", "class"}],
            evidence.file,
        )
    if kind == "oracle_callable":
        call_parts = oracle_qualified_name(ref.symbol)
        if not call_parts:
            return []
        scope = ref.metadata.get("oracle_scope")
        keys = [call_parts]
        if scope and len(call_parts) == 1:
            schema, package = scope
            if package:
                local = index.oracle_callables.get((schema, package, call_parts[0]), [])
                if local:
                    return _oracle_implementations(local)
            keys = [(schema, call_parts[0])]
        elif scope and len(call_parts) == 2:
            keys.append((scope[0], *call_parts))
        resolved = []
        for key in keys:
            matches = index.oracle_callables.get(key, [])
            package_key = key[:2]
            if (
                len(key) == 3
                and package_key in index.oracle_packages
                and package_key != tuple(scope or ())
                and not any("/package/" in _canonical(node) for node in matches)
            ):
                continue  # A known specification establishes external visibility.
            resolved.extend(_oracle_implementations(matches))
        return resolved
    kind = next(iter(ref.expected_types), "")
    embedded = rule in {
        "link.literal_select",
        "link.oracle_select",
        "link.literal_dml",
        "link.oracle_dml",
    }
    if embedded or evidence.adapter in {"postgres", "dbt", "mysql", "tsql"}:
        dialect = ref.metadata.get("embedded_dialect") or (
            evidence.adapter
            if evidence.adapter in {"mysql", "tsql"}
            else "oracle"
            if rule in {"link.oracle_select", "link.oracle_dml"}
            else "pg"
        )
        if kind == "table":
            return index.relations(ref.symbol, dialect, ref.namespace_hint)
        if kind == "column":
            if ref.namespace_hint:
                relation_name = unquote(ref.namespace_hint.rsplit("/", 1)[-1])
                relations = index.relations(relation_name, dialect, ref.namespace_hint)
                if len(relations) != 1:
                    return relations
                return index.columns(ref.symbol, ref.namespace_hint)
            tables = [r for r in peers if r.expected_types == ["table"]]
            if ref.metadata.get("access") == "write":
                tables = [r for r in tables if r.metadata.get("access") == "write"]
            # Scope information does not survive an arbitrary multi-relation adapter query.
            if embedded:
                relations = index.relations(ref.qualifier or "", dialect, None)
            elif len(tables) == 1 and ref.qualifier in (None, tables[0].symbol):
                relations = index.relations(tables[0].symbol, dialect, tables[0].namespace_hint)
            else:
                return []
            if len(relations) != 1:
                return relations
            return index.columns(ref.symbol, _canonical(relations[0]).rsplit("/", 1)[0])
    if rule in {"oracle.synonym", "oracle.anchor", "oracle.view_relation", "oracle.dml_relation"}:
        if remote and rule in {"oracle.synonym", "oracle.anchor"}:
            return []
        if rule == "oracle.synonym" and len(_parts(ref.symbol, "oracle")) == 1:
            # An unqualified synonym target depends on the deployment session.
            return []
        return _qualified(index, ref.symbol, kind, "oracle")
    if rule == "migration.dml":
        dialect = ref.metadata.get("dialect") or "pg"
        dialect = "pg" if dialect == "postgres" else dialect
        return _qualified(index, ref.symbol, kind, dialect)
    if rule in {"python.orm_column", "python.orm_table", "python.foreign_key", "python.orm_access"}:
        return [
            n for dialect in _SQL_BY_SCHEME for n in _qualified(index, ref.symbol, kind, dialect)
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


def _oracle_implementations(nodes: list[DependencyNode]) -> list[DependencyNode]:
    # A package spec and its body describe the same public callable.
    return [n for n in nodes if "/package_body/" in _canonical(n)] or nodes


def _orm_refs(index: _Index, ref: SymbolReference) -> list[SymbolReference]:
    symbol, _, attribute = ref.symbol.rpartition(".")
    models = _project(index.python.get(ref.symbol, []), ref.evidence[0].file)
    if not models and ref.metadata.get("access") == "read":
        models = _project(index.python.get(symbol, []), ref.evidence[0].file)
    else:
        attribute = ""
    models = [model for model in models if model.metadata.get("orm_table")]
    if len(models) != 1:
        return []
    model = models[0]
    table = str(model.metadata["orm_table"])
    props = (attribute,) if attribute else ref.metadata["orm_properties"]
    columns = model.metadata["orm_columns"]
    return [
        ref.model_copy(update={"expected_types": ["table"], "symbol": table}),
        *(
            ref.model_copy(
                update={"expected_types": ["column"], "symbol": f"{table}.{columns[prop]}"}
            )
            for prop in props
            if prop in columns
        ),
    ]


def _java_rank(node: DependencyNode, ref: SymbolReference) -> int | None:
    return java_call_rank(
        PositionalSignature.model_validate(node.metadata["positional_signature"]),
        ref.metadata.get("call_shape", {}),
    )


def _resolve(
    index: _Index,
    ref: SymbolReference,
    peers: list[SymbolReference],
    remote: bool,
    edges: list[DependencyEdge],
    diagnostics: list[LinkDiagnostic],
) -> None:
    candidates = _candidates(index, ref, peers, remote)
    kind = ref.expected_types[0] if ref.expected_types else ""
    is_call = kind in {"python_callable", "oracle_callable", "ecma_callable", "java_callable"}
    duplicate = is_call and len(candidates) == 1 and len(candidates[0].evidence) > 1
    if len(candidates) != 1 or duplicate or (not is_call and candidates[0].id == ref.source_id):
        if not candidates and kind == "java_type":
            return  # The explicit import is outside the scanned repository.
        if not candidates and kind == "ecma_callable" and not ref.metadata.get("module_path"):
            return
        if (
            not candidates
            and ref.evidence[0].rule_id in {"python.import", "python.from_import", "python.call"}
            and not ref.symbol.startswith(".")
            and ref.symbol.split(".")[0] not in index.python_roots
        ):
            return
        if (
            not candidates
            and ref.evidence[0].rule_id == "oracle.call"
            and len(oracle_qualified_name(ref.symbol)) == 1
        ):
            return  # Built-ins and local expressions are outside that callable inventory.
        diagnostics.append(
            LinkDiagnostic(
                "ambiguous" if len(candidates) > 1 or duplicate else "unresolved",
                ref,
                tuple(sorted(n.id for n in candidates)),
            )
        )
        return
    certainty = ref.certainty
    if kind == "java_callable":
        rank = _java_rank(candidates[0], ref)
        if rank is None:
            diagnostics.append(LinkDiagnostic("incompatible_call", ref, (candidates[0].id,)))
            return
        if certainty == Certainty.CONFIRMED and (
            rank % 4 == 3 or candidates[0].metadata.get("java_virtual_dispatch")
        ):
            certainty = Certainty.INFERRED
    edges.append(
        DependencyEdge(
            source_id=ref.source_id,
            target_id=candidates[0].id,
            relationship="calls" if is_call else "references",
            certainty=certainty,
            confidence=min(ref.confidence, 0.5) if certainty != ref.certainty else ref.confidence,
            evidence=[
                evidence.model_copy(update={"certainty": certainty}) for evidence in ref.evidence
            ],
            metadata=ref.metadata,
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
            refs.append((ref_scoped, groups[ref.source_id], remote))
    index = _Index(nodes)
    diagnostics: list[LinkDiagnostic] = []
    for operation in index.operations:
        if not operation.metadata.get("java_provider"):
            continue
        operations = index.ids[_canonical(operation)]
        documented = [item for item in operations if item.evidence[0].adapter == "openapi"]
        providers = [item for item in operations if item.metadata.get("java_provider")]
        if len(documented) == len(providers) == 1:
            edges.append(DependencyEdge(
                source_id=documented[0].id, target_id=operation.id,
                relationship="implemented_by", certainty=Certainty.CONFIRMED,
                confidence=1, evidence=operation.evidence,
            ))
    for ref, peers, remote in refs:
        if ref.expected_types == ["orm_access"]:
            resolved = _orm_refs(index, ref)
            if not resolved and ref.metadata.get("access") == "write":
                diagnostics.append(LinkDiagnostic("unsupported_sql", ref, ()))
            for candidate in resolved:
                _resolve(index, candidate, peers, remote, edges, diagnostics)
        elif ref.expected_types == ["sql_statement"]:
            expanded, incomplete = _embedded(ref, index)
            if incomplete:
                diagnostics.append(LinkDiagnostic("unsupported_sql", ref, ()))
            for bound in expanded:
                _resolve(index, bound, peers, remote, edges, diagnostics)
        else:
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
