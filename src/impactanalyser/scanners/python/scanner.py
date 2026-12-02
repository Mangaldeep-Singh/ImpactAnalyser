"""Extract scoped Python definitions without importing source modules."""

import ast
from keyword import iskeyword
from pathlib import Path

from impactanalyser.core.identifiers import python_symbol_id
from impactanalyser.core.models import DependencyNode


def _module_name(relative: Path, root: Path | None) -> str:
    parts = relative.with_suffix("").parts
    start = 0
    for index, name in enumerate(parts[:-1]):
        directory = root.joinpath(*parts[: index + 1]) if root is not None else None
        if not name.isidentifier() or iskeyword(name):
            start = index + 1
        elif name == "src" and (directory is None or not (directory / "__init__.py").is_file()):
            start = index + 1
        elif directory is not None and any(
            (directory / marker).is_file() for marker in ("pyproject.toml", "setup.cfg", "setup.py")
        ):
            start = index + 1
    # Without a clearer layout boundary, use an explicitly marked flat package chain.
    if start == 0 and root is not None:
        package = len(parts) - 1
        while package and (root.joinpath(*parts[:package]) / "__init__.py").is_file():
            package -= 1
        if package < len(parts) - 1:
            start = package
    parts = parts[start:]
    if len(parts) > 1 and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def definitions(source: str, relative: Path, root: Path | None = None) -> list[DependencyNode]:
    module = _module_name(relative, root)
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
    return definitions(path.read_text(encoding="utf-8"), relative, repository_root.resolve())
