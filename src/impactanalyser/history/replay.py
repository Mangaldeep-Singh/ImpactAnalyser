"""Materialize source-backed schema state from forward migration observations."""

import ast
import re
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import PurePosixPath
from urllib.parse import quote, unquote

from impactanalyser.core.identifiers import database_identifier
from impactanalyser.core.models import (
    AdapterResult,
    Certainty,
    DependencyNode,
    SymbolReference,
    UnknownBoundary,
)
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.sql.postgres import analyze_relational


def _ordered(
    results: list[AdapterResult], sources: dict[str, str], boundaries: list[UnknownBoundary]
) -> Iterator[DependencyNode]:
    files: dict[str, list[DependencyNode]] = {}
    revisions: dict[tuple[str, str], str] = {}
    parents: dict[str, tuple[str, ...]] = {}
    invalid: set[str] = set()
    for result in results:
        for node in result.nodes:
            if node.node_type != "migration_operation":
                continue
            name = node.source_file
            files.setdefault(name, []).append(node)
    for name in sources:
        if name.endswith(".py") and "/alembic/versions/" in "/" + name:
            folder = str(PurePosixPath(name).parent)
            try:
                tree = ast.parse(sources[name])
                values = {
                    target.id: ast.literal_eval(stmt.value)
                    for stmt in tree.body
                    if isinstance(stmt, ast.Assign)
                    for target in stmt.targets
                    if isinstance(stmt, ast.Assign)
                    if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}
                }
                values.update(
                    {
                        stmt.target.id: ast.literal_eval(stmt.value)
                        for stmt in tree.body
                        if isinstance(stmt, ast.AnnAssign)
                        and isinstance(stmt.target, ast.Name)
                        and stmt.target.id in {"revision", "down_revision"}
                        and stmt.value is not None
                    }
                )
            except (SyntaxError, ValueError, RecursionError):
                invalid.add(folder)
                continue
            revision, previous = values.get("revision"), values.get("down_revision")
            if isinstance(revision, str):
                if (folder, revision) in revisions:
                    invalid.add(folder)
                revisions[(folder, revision)] = name
            parents[name] = tuple(
                value
                for value in (previous if isinstance(previous, tuple) else (previous,))
                if isinstance(value, str)
            )
    streams: dict[str, dict[str, tuple[str, ...]]] = {}
    for name, previous in parents.items():
        folder = str(PurePosixPath(name).parent)
        if any((folder, parent) not in revisions for parent in previous):
            invalid.add(folder)
        streams.setdefault(folder, {})[name] = tuple(
            revisions[(folder, parent)] for parent in previous if (folder, parent) in revisions
        )
    for folder, graph in streams.items():
        try:
            tuple(TopologicalSorter(graph).static_order())
        except CycleError:
            invalid.add(folder)
    for name in sorted(files):
        if name.endswith(".py") and str(PurePosixPath(name).parent) in invalid:
            entry = files.pop(name)[0].evidence[0]
            boundaries.append(
                UnknownBoundary(
                    reason="Alembic revision ordering is incomplete or ambiguous",
                    evidence=[
                        entry.model_copy(
                            update={
                                "rule_id": "migration.revision_order",
                                "certainty": Certainty.UNKNOWN,
                            }
                        )
                    ],
                )
            )
    done: set[str] = set()
    visiting: set[str] = set()

    def visit(name: str) -> Iterator[DependencyNode]:
        if name in done or name in visiting or (name not in files and name not in parents):
            return
        visiting.add(name)
        for previous in parents.get(name, ()):
            prior = revisions.get((str(PurePosixPath(name).parent), previous))
            if prior:
                yield from visit(prior)
        for operation in files.get(name, []):
            if operation.metadata["operation"] == "include":
                target = PurePosixPath(operation.metadata["target"])
                if not target.is_absolute() and ".." not in target.parts and not target.drive:
                    if operation.metadata.get("relative"):
                        target = PurePosixPath(name).parent / target
                    yield from visit(target.as_posix())
            elif operation.metadata.get("phase") in {"upgrade", "forward"}:
                yield operation
        visiting.remove(name)
        done.add(name)

    def sort_key(name: str) -> tuple[object, ...]:
        match = re.match(r"[VU]([0-9._]+)__", PurePosixPath(name).name, re.I)
        version = tuple(map(int, re.findall(r"\d+", match[1]))) if match else ()
        return (
            0 if name.endswith((".yaml", ".yml")) else 1,
            str(PurePosixPath(name).parent),
            bool(re.match(r"R__", PurePosixPath(name).name, re.I)),
            version,
            name,
        )

    for name in sorted(files, key=sort_key):
        yield from visit(name)


def _node(
    operation: DependencyNode, sources: dict[str, str], identity: str, kind: str, line: int
) -> DependencyNode:
    rows = sources[operation.source_file].splitlines()
    evidence = operation.evidence[0].model_copy(
        update={
            "line": line,
            "snippet": rows[line - 1][:500] if 1 <= line <= len(rows) else "",
            "rule_id": "migration.schema_declaration",
        }
    )
    return DependencyNode(
        id=identity,
        name=unquote(
            identity.rsplit("/", 1)[-1] if kind == "column" else identity.rsplit("/", 2)[-2]
        ),
        node_type=kind,
        source_file=operation.source_file,
        source_line=line,
        evidence=[evidence],
    )


def replay_schema(results: list[AdapterResult], sources: dict[str, str]) -> AdapterResult:
    nodes: dict[str, DependencyNode] = {}
    refs: dict[str, list[SymbolReference]] = {}
    boundaries: list[UnknownBoundary] = []
    for operation in _ordered(results, sources, boundaries):
        meta = operation.metadata
        kind = meta["operation"]
        identity = meta.get("target_id")
        line = operation.source_line or 1
        if sql := meta.get("declaration_sql"):
            dialect = meta.get("dialect") or str(identity).partition("://")[0]
            source = "\n" * (line - 1) + sql
            result = (
                analyze_oracle(source, operation.source_file)
                if dialect == "oracle"
                else analyze_relational(
                    source,
                    operation.source_file,
                    {
                        "mysql": "mysql",
                        "tsql": "tsql",
                    }.get(dialect, "postgres"),
                )
            )
            for node in result.nodes:
                if node.node_type in {"table", "column", "view", "synonym"}:
                    references = [r for r in result.references if r.source_id == node.id]
                    if meta.get("declaration_anchored"):
                        node = _node(operation, sources, node.id, node.node_type, line)
                        references = [
                            ref.model_copy(
                                update={
                                    "evidence": [
                                        item.model_copy(
                                            update={
                                                "line": line,
                                                "snippet": operation.evidence[0].snippet,
                                            }
                                        )
                                        for item in ref.evidence
                                    ]
                                }
                            )
                            for ref in references
                        ]
                    nodes[node.id] = node
                    refs[node.id] = references
            continue
        if not isinstance(identity, str):
            continue
        if kind in {"drop_table", "drop_view", "drop_column", "rename_table", "rename_column"}:
            relation = identity.removesuffix("/table")
            keys = [
                key
                for key in nodes
                if key == identity
                or (
                    kind in {"drop_table", "rename_table"} and key.startswith(relation + "/column/")
                )
            ]
            replacement = meta.get("replacement_id")
            for key in keys:
                original = nodes.pop(key)
                refs.pop(key, None)
                if replacement:
                    renamed = replacement
                    if key != identity:
                        renamed = replacement.removesuffix("/table") + key[len(relation) :]
                    nodes[renamed] = _node(operation, sources, renamed, original.node_type, line)
        if kind == "create_table":
            nodes[identity] = _node(operation, sources, identity, "table", line)
        if kind == "alter_column" and (previous := nodes.get(identity)) is not None:
            nodes[identity] = previous.model_copy(
                update={
                    "metadata": {
                        **previous.metadata,
                        "migration_alteration": str(
                            meta.get("change_sql")
                            or meta.get("newDataType")
                            or operation.evidence[0].snippet
                        ),
                    }
                }
            )
        if kind == "add_column" and "/column/" in identity:
            nodes[identity] = _node(operation, sources, identity, "column", line)
        if kind in {"create_table", "add_column"}:
            for name, at in meta.get("columns", ()):
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$#]*", name):
                    continue
                value = quote(
                    database_identifier(name, identity.partition("://")[0]),
                    safe="._-$:{}",
                )
                parent = identity.partition("/column/")[0].removesuffix("/table")
                column_id = f"{parent}/column/{value}"
                nodes[column_id] = _node(operation, sources, column_id, "column", at)
    return AdapterResult(
        nodes=list(nodes.values()),
        references=[ref for key in nodes for ref in refs.get(key, ())],
        boundaries=boundaries,
    )
