"""Conservative Python AST scanner for definitions and direct name references."""

import ast
from pathlib import Path

from impactanalyser.core.models import DependencyNode


def scan_python_file(path: Path, repository_root: Path) -> list[DependencyNode]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    relative_path = path.resolve().relative_to(repository_root.resolve()).as_posix()
    nodes: list[DependencyNode] = []

    for item in ast.walk(tree):
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(item, ast.ClassDef) else "function"
            qualified_id = f"python:{relative_path}:{item.name}:{item.lineno}"
            nodes.append(
                DependencyNode(
                    id=qualified_id,
                    name=item.name,
                    node_type=kind,
                    source_file=relative_path,
                    source_line=item.lineno,
                )
            )
    return nodes
