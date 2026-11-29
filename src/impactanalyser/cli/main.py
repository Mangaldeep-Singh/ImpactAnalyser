"""ImpactAnalyser command-line interface."""

import json
from pathlib import Path

import typer

from impactanalyser import __version__
from impactanalyser.scanners.oracle.adapter import coverage_report
from impactanalyser.scanners.python.scanner import scan_python_file

app = typer.Typer(no_args_is_help=True, help="Analyze the impact of software changes.")


@app.callback()
def version() -> None:
    """ImpactAnalyser CLI."""


@app.command()
def version_info() -> None:
    """Print the installed version."""
    typer.echo(f"ImpactAnalyser {__version__}")


@app.command()
def scan_python(
    path: Path = typer.Argument(..., exists=True, file_okay=True, dir_okay=False),
    repository_root: Path = typer.Option(Path.cwd(), "--root", help="Repository root"),
) -> None:
    """Extract Python class and function definitions from one file."""
    nodes = scan_python_file(path, repository_root)
    typer.echo(json.dumps([node.model_dump() for node in nodes], indent=2))


@app.command()
def oracle_coverage() -> None:
    """Show current Oracle adapter coverage and known limitations."""
    typer.echo(json.dumps(coverage_report().__dict__, indent=2))
