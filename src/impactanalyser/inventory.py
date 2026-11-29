"""Local, deterministic inventory of a stationary checkout."""

import ast
import json
import stat
from pathlib import Path

import yaml

from impactanalyser.core.identifiers import python_symbol_id
from impactanalyser.core.models import (
    DependencyNode,
    InventoryFile,
    InventoryReport,
    ParseFailure,
    SkippedFile,
)

EXCLUDED = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)
TYPES = {
    ".py": "python",
    ".sql": "sql",
    ".pks": "oracle_plsql",
    ".pkb": "oracle_plsql",
    ".pls": "oracle_plsql",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
}


def migration(path: Path) -> str | None:
    dirs = path.parts[:-1]
    pairs = set(zip(dirs, dirs[1:], strict=False))
    if ("alembic", "versions") in pairs:
        return "alembic"
    if ("db", "migration") in pairs or "migrations" in dirs:
        return "flyway"
    if path.name.lower().startswith("db.changelog."):
        return "liquibase"
    return None


def definitions(source: str, relative: Path) -> list[DependencyNode]:
    module = ".".join(relative.with_suffix("").parts)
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


def scan_repository(
    root: Path, exclusions: tuple[str, ...] = (), max_bytes: int = 2_000_000
) -> InventoryReport:
    report = InventoryReport(repository_root=".")
    excluded = EXCLUDED.union(exclusions)
    if root.is_symlink() or root.is_junction():
        raise ValueError("Repository root is a link")
    pending = sorted(root.iterdir(), reverse=True)
    while pending:
        path = pending.pop()
        relative = path.relative_to(root)
        name = relative.as_posix()
        stage = "filesystem"
        try:
            info = path.lstat()
            reason = None
            if path.name in excluded or name in excluded:
                reason = "excluded"
            elif stat.S_ISLNK(info.st_mode) or path.is_junction():
                reason = "link"
            elif stat.S_ISDIR(info.st_mode):
                pending.extend(sorted(path.iterdir(), reverse=True))
                continue
            elif not stat.S_ISREG(info.st_mode):
                reason = "special_file"
            elif info.st_size > max_bytes:
                reason = "too_large"
            if reason:
                report.skipped_files.append(SkippedFile(path=name, reason=reason))
                continue
            kind = TYPES.get(path.suffix.lower(), "other")
            item = InventoryFile(
                path=name, file_type=kind, size_bytes=info.st_size, migration=migration(relative)
            )
            report.files.append(item)
            if kind == "other":
                continue
            stage = "utf8"
            with path.open("rb") as stream:
                data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                report.files.pop()
                report.skipped_files.append(SkippedFile(path=name, reason="too_large"))
                continue
            source = data.decode("utf-8")
            stage = kind
            if kind == "python":
                item.symbols = definitions(source, relative)
            elif kind in {"json", "yaml"}:
                doc = json.loads(source) if kind == "json" else yaml.safe_load(source)
                if isinstance(doc, dict) and (
                    isinstance(doc.get("openapi"), str)
                    and doc["openapi"].startswith("3.")
                    or doc.get("swagger") == "2.0"
                ):
                    item.file_type = "openapi"
        except (OSError, ValueError, SyntaxError, yaml.YAMLError, RecursionError) as exc:
            report.parse_failures.append(
                ParseFailure(
                    path=name,
                    parser=stage,
                    error_type=type(exc).__name__,
                    message=f"Failed during {stage}",
                    line=getattr(exc, "lineno", None),
                )
            )
    for records in (report.files, report.skipped_files, report.parse_failures):
        records.sort(key=lambda record: record.path)
    return report
