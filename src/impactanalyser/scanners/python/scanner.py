"""Extract scoped Python definitions without importing source modules."""

import ast
from pathlib import Path

from impactanalyser.core.identifiers import python_symbol_id
from impactanalyser.core.models import DependencyNode


def definitions(source: str, relative: Path) -> list[DependencyNode]:
    parts = relative.with_suffix("").parts
    if len(parts) > 1 and parts[0] == "src":
        parts = parts[1:]
    if len(parts) > 1 and parts[-1] == "__init__":
        parts = parts[:-1]
    module = ".".join(parts)
    result = []
    pending: list[tuple[ast.AST, str]] = [(ast.parse(source), "")]
    while pending:
        node, scope = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope += node.name
            result.append(
                DependencyNode(
                    id=python_symbol_id(module, scope),
                    name=node.name,
                    node_type="class" if isinstance(node, ast.ClassDef) else "function",
                    source_file=relative.as_posix(),
                    source_line=node.lineno,
                )
            )
            scope += "."
        pending.extend((child, scope) for child in reversed(list(ast.iter_child_nodes(node))))
    return result


def scan_python_file(path: Path, repository_root: Path) -> list[DependencyNode]:
    relative = path.resolve().relative_to(repository_root.resolve())
    return definitions(path.read_text(encoding="utf-8"), relative)
