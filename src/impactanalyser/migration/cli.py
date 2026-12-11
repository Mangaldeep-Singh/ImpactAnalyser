"""CLI for local synthesis, planning, and structural verification."""

import stat
from enum import StrEnum
from pathlib import Path

import typer
from pydantic import BaseModel

from impactanalyser.agents import Synthesis, synthesize
from impactanalyser.api.service import ReportService
from impactanalyser.history.models import CompareReport
from impactanalyser.migration.planning import MigrationPlan, plan_migration, verify_migration

agents_app = typer.Typer(no_args_is_help=True, help="Summarize deterministic impact evidence.")
migration_app = typer.Typer(no_args_is_help=True, help="Plan and verify migrations from reports.")
_MAX_REPORT_BYTES = 8 * 1024 * 1024


class OutputFormat(StrEnum):
    JSON = "json"
    TEXT = "text"


def _read[Model: BaseModel](path: Path, model: type[Model]) -> Model:
    try:
        if path.is_junction() or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Expected a regular file")
        with path.open("rb") as stream:
            data = stream.read(_MAX_REPORT_BYTES + 1)
        if len(data) > _MAX_REPORT_BYTES:
            raise ValueError("Input exceeds the report size limit")
        return model.model_validate_json(data)
    except (OSError, ValueError) as exc:
        typer.echo(f"Could not read a valid {model.__name__} JSON input.", err=True)
        raise typer.Exit(1) from exc


@agents_app.command()
def summarize(report: Path, format: OutputFormat = OutputFormat.TEXT) -> None:
    """Generate a bounded offline summary of an impact report."""
    summary = synthesize(_read(report, CompareReport))
    if format == OutputFormat.JSON:
        typer.echo(summary.model_dump_json(indent=2))
        return
    typer.echo(f"Coverage: {summary.coverage}. Diagnostics: {summary.diagnostics_count}")
    for specialist in summary.specialists:
        typer.echo(f"{specialist.role.value}")
        for claim in specialist.claims:
            typer.echo(f"  [{claim.certainty.value}] {claim.statement} ({claim.finding_id})")
    if summary.omitted_findings:
        typer.echo(f"Omitted findings: {summary.omitted_findings}")
    if summary.omitted_diagnostics:
        typer.echo(f"Omitted diagnostics: {summary.omitted_diagnostics}")


@migration_app.command("plan")
def make_plan(
    report: Path, synthesis: Path | None = None, format: OutputFormat = OutputFormat.TEXT
) -> None:
    """Generate a staged plan from an impact report."""
    source = _read(report, CompareReport)
    advisory = _read(synthesis, Synthesis) if synthesis is not None else None
    try:
        plan = plan_migration(source, advisory)
    except ValueError as exc:
        typer.echo("Synthesis does not match the report evidence.", err=True)
        raise typer.Exit(1) from exc
    if format == OutputFormat.JSON:
        typer.echo(plan.model_dump_json(indent=2))
        return
    typer.echo(f"Migration strategy: {plan.strategy}")
    for gate in plan.manual_gates:
        citation = f" ({gate.evidence_id})" if gate.evidence_id else ""
        typer.echo(f"Manual review: {gate.reason}{citation}")
    for step in plan.steps:
        typer.echo(f"{step.phase.value}: {step.action}")
        typer.echo(f"  Rollback trigger: {step.rollback_trigger}")
        for check in step.checks:
            typer.echo(f"  Check: {check}")


@migration_app.command()
def verify(
    report: Path,
    plan: Path,
    observed: Path | None = None,
    format: OutputFormat = OutputFormat.TEXT,
) -> None:
    """Verify plan integrity and optional post-change source evidence."""
    comparison = _read(report, CompareReport)
    service = ReportService.from_environment()
    try:
        ledger = service.archived_signoffs(comparison)
    except (OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    result = verify_migration(
        comparison,
        _read(plan, MigrationPlan),
        _read(observed, CompareReport) if observed is not None else None,
        ledger=ledger,
    )
    if format == OutputFormat.JSON:
        typer.echo(result.model_dump_json(indent=2))
    else:
        typer.echo(f"Verification: {result.status}")
        for check in result.checks:
            citation = f" ({check.evidence_id})" if check.evidence_id else ""
            typer.echo(f"{check.status} {check.name}: {check.detail}{citation}")
    if result.status == "failed":
        raise typer.Exit(1)
