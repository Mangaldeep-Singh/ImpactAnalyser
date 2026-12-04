"""ImpactAnalyser command-line interface."""

import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from impactanalyser import __version__
from impactanalyser.history.cli import app as history_app
from impactanalyser.inventory import scan_repository
from impactanalyser.migration.cli import agents_app, migration_app
from impactanalyser.scanners.oracle.adapter import coverage_report
from impactanalyser.scanners.python.scanner import scan_python_file

app = typer.Typer(no_args_is_help=True, help="Analyze the impact of software changes.")
app.add_typer(history_app, name="history")
app.add_typer(agents_app, name="agents")
app.add_typer(migration_app, name="migration")


class OutputFormat(StrEnum):
    json = "json"
    text = "text"


@app.command()
def scan(
    path: Path,
    format: OutputFormat = OutputFormat.text,
    exclude: list[str] = typer.Option(None, "--exclude"),  # noqa: B008
    max_bytes: int = typer.Option(2_000_000, min=0),
) -> None:
    """Inventory a local repository."""
    try:
        report = scan_repository(path, tuple(exclude or ()), max_bytes)
    except (OSError, ValueError) as exc:
        typer.echo(f"Cannot scan repository: {exc}", err=True)
        raise typer.Exit(1) from exc
    if format == OutputFormat.json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        for item in report.files:
            typer.echo(f"{item.file_type} {item.path}")
        for failure in report.parse_failures:
            typer.echo(f"{failure.error_type} {failure.path}")
        for skip in report.skipped_files:
            typer.echo(f"{skip.reason} {skip.path}")


@app.callback()
def version() -> None:
    """ImpactAnalyser CLI."""


@app.command()
def version_info() -> None:
    """Print the installed version."""
    typer.echo(f"ImpactAnalyser {__version__}")


@app.command()
def scan_python(
    path: Path,
    repository_root: Annotated[
        Path | None,
        typer.Option("--root", help="Repository root (inferred from the file by default)"),
    ] = None,
) -> None:
    """Extract Python class and function definitions from one file."""
    try:
        file = path.resolve()
        root = repository_root.resolve() if repository_root is not None else _python_root(file)
        if not file.is_relative_to(root):
            typer.echo(f"Cannot scan Python: file is outside the specified root: {path}", err=True)
            raise typer.Exit(1)
        nodes = scan_python_file(file, root)
    except FileNotFoundError as exc:
        typer.echo(f"Cannot scan Python: file not found: {path}", err=True)
        raise typer.Exit(1) from exc
    except (OSError, UnicodeError, RuntimeError) as exc:
        typer.echo(f"Cannot scan Python: cannot read file: {path}", err=True)
        raise typer.Exit(1) from exc
    except SyntaxError as exc:
        typer.echo(f"Cannot scan Python: syntax error at line {exc.lineno}: {path}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps([node.model_dump() for node in nodes], indent=2))


def _python_root(file: Path) -> Path:
    for parent in file.parents:
        if (parent / ".git").exists() or (parent / "pyproject.toml").is_file():
            return parent
        if parent.name == "src" and not (parent / "__init__.py").is_file():
            return parent.parent
    cwd = Path.cwd().resolve()
    return cwd if file.is_relative_to(cwd) else file.parent


@app.command()
def oracle_coverage() -> None:
    """Show current Oracle adapter coverage and known limitations."""
    typer.echo(json.dumps(coverage_report().__dict__, indent=2))
