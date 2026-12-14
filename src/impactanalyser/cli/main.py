"""ImpactAnalyser command-line interface."""

import json
import subprocess
import sys
from enum import StrEnum
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer

from impactanalyser import __version__
from impactanalyser.ci_cli import app as ci_app
from impactanalyser.export.cli import export_report
from impactanalyser.gates_cli import app as gates_app
from impactanalyser.history.callers import lookup_callers
from impactanalyser.history.cli import app as history_app
from impactanalyser.history.git_reader import HistoryError, list_refs
from impactanalyser.inventory import scan_repository
from impactanalyser.languages.registry import profile_repository
from impactanalyser.migration.cli import agents_app, migration_app
from impactanalyser.scanners.oracle.adapter import coverage_report
from impactanalyser.scanners.python.scanner import scan_python_file

app = typer.Typer(no_args_is_help=True, help="Analyze the impact of software changes.")
app.add_typer(history_app, name="history")
app.add_typer(agents_app, name="agents")
app.add_typer(migration_app, name="migration")
app.add_typer(gates_app, name="gates")
app.add_typer(ci_app, name="ci")
app.command("export")(export_report)


class OutputFormat(StrEnum):
    json = "json"
    text = "text"


@app.command()
def refs(repo: Path, format: OutputFormat = OutputFormat.text) -> None:
    """List branches and tags from a local Git checkout."""
    try:
        report = list_refs(repo)
    except (HistoryError, OSError, UnicodeError, RuntimeError) as exc:
        typer.echo("Cannot list refs for the requested Git checkout.", err=True)
        raise typer.Exit(1) from exc
    if format == OutputFormat.json:
        typer.echo(report.model_dump_json(indent=2))
        return
    current_fallback = "(non-UTF-8 name)" if report.current_branch_non_utf8 else "(detached)"
    typer.echo(f"Current branch: {report.current_branch or current_fallback}")
    typer.echo(f"HEAD: {report.head_sha or '(no commit)'}")
    typer.echo(f"Suggested base: {report.default_base}")
    for label, names, truncated in (
        ("Local branches", report.local_branches, report.local_branches_truncated),
        ("Remote-tracking refs", report.remote_branches, report.remote_branches_truncated),
        ("Tags", report.tags, report.tags_truncated),
    ):
        suffix = " (truncated)" if truncated else ""
        typer.echo(f"{label}{suffix}:")
        for name in names:
            typer.echo(f"  {name}")
    if report.non_utf8_refs_omitted:
        typer.echo("Some ref names could not be displayed as UTF-8. Use HEAD or a commit SHA.")

@app.command()
def profile(
    repo: Path,
    ref: str = "HEAD",
    format: OutputFormat = OutputFormat.text,
) -> None:
    """Detect language families in one committed repository revision."""
    try:
        report = profile_repository(repo, ref)
    except (HistoryError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if format == OutputFormat.json:
        typer.echo(report.model_dump_json(indent=2))
        return
    typer.echo(f"Language profile at {report.commit_sha}")
    for label, entries in (
        ("Supported", report.supported_languages),
        ("Unsupported", report.unsupported_languages),
    ):
        for entry in entries:
            typer.echo(f"{label}: {entry.label} ({entry.file_count}) [{entry.layer}] / {entry.key}")
    if report.skipped_files:
        typer.echo(f"Skipped files: {report.skipped_files}")


@app.command()
def callers(
    symbol: str,
    repo: Annotated[Path, typer.Option("--repo")],
    ref: Annotated[str, typer.Option("--ref")] = "HEAD",
    output_format: Annotated[OutputFormat, typer.Option("--format")] = OutputFormat.text,
) -> None:
    """Inspect direct and transitive static callers at a Git revision."""
    try:
        report = lookup_callers(repo, symbol, ref)
    except (HistoryError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if output_format == OutputFormat.json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        typer.echo(f"Callers of {report.target_id} at {report.commit_sha}")
        for caller in report.callers:
            locations = " <- ".join(
                f"{hop.evidence[0].file}:{hop.evidence[0].line}" for hop in caller.hops
            )
            typer.echo(f"{caller.certainty}: {caller.caller_id} via {locations}")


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


def _launch(module: str, arguments: list[str]) -> None:
    if find_spec(module) is None:
        typer.echo(f"Cannot launch {module}: install the required project dependencies.", err=True)
        raise typer.Exit(1)
    try:
        result = subprocess.run([sys.executable, "-m", module, *arguments], check=False)
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except OSError:
        typer.echo(f"Cannot launch {module}.", err=True)
        raise typer.Exit(1) from None
    if result.returncode:
        raise typer.Exit(result.returncode)


@app.command()
def serve(
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8000,
) -> None:
    """Launch the local FastAPI service on the loopback interface."""
    _launch(
        "uvicorn",
        [
            "impactanalyser.api.app:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
    )


@app.command()
def ui(
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8501,
) -> None:
    """Launch the local Streamlit dashboard (requires the dashboard extra)."""
    dashboard = Path(__file__).resolve().parents[1] / "ui" / "dashboard.py"
    _launch(
        "streamlit",
        [
            "run",
            str(dashboard),
            "--server.address",
            "127.0.0.1",
            "--server.port",
            str(port),
            "--browser.gatherUsageStats",
            "false",
        ],
    )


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
