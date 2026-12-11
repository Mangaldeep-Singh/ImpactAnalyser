"""CLI entry points for the local manual-review ledger."""

from enum import StrEnum
from typing import Annotated

import typer

from impactanalyser.api.service import ReportService, canonical_report_id
from impactanalyser.governance import SignoffRequest

app = typer.Typer(no_args_is_help=True, help="Review and sign off stored manual gates.")


class DecisionOption(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


@app.command("list")
def list_gates(report_id: str) -> None:
    """Show gate status and append-only audit history as JSON."""
    try:
        result = ReportService.from_environment().signoffs(canonical_report_id(report_id))
        if result is None:
            raise ValueError("Report not found")
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(result.model_dump_json(indent=2))


@app.command()
def signoff(
    report_id: str, gate_id: str, *,
    reviewer: Annotated[str, typer.Option()],
    decision: Annotated[DecisionOption, typer.Option()],
    rationale: Annotated[str, typer.Option()],
    ticket: str | None = None,
) -> None:
    """Record a decision against the stored report's current committed revision pair."""
    try:
        request = SignoffRequest(
            gate_id=gate_id, reviewer=reviewer, decision=decision.value,
            rationale=rationale, ticket_ref=ticket,
        )
    except ValueError as exc:
        typer.echo("Invalid reviewer, decision, gate ID, rationale, or ticket.", err=True)
        raise typer.Exit(1) from exc
    try:
        result = ReportService.from_environment().record_signoff(
            canonical_report_id(report_id), request,
        )
        if result is None:
            raise ValueError("Report not found")
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(result.model_dump_json(indent=2))
