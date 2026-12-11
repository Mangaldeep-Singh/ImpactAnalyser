"""Commands for evaluating PR impact and producing SARIF artifacts."""

import json
from pathlib import Path
from typing import Annotated

import typer

from impactanalyser.api.service import ReportService
from impactanalyser.ci import MergePolicy, evaluate_gate, sarif_document
from impactanalyser.export.cli import load_report, write_output

app = typer.Typer(no_args_is_help=True, help="Evaluate pull-request impact and emit SARIF.")


@app.command()
def gate(
    report_id_or_json: str,
    *,
    fail_on_confirmed: bool = True,
    fail_on_inferred: bool = False,
    fail_on_unapproved_gates: bool = True,
    allow_partial_coverage: bool = False,
    expected_head: str | None = None,
    sarif_output: Path | None = None,
) -> None:
    """Print a policy decision as JSON and exit 1 when the policy blocks merging."""
    try:
        policy = MergePolicy(
            fail_on_confirmed=fail_on_confirmed, fail_on_inferred=fail_on_inferred,
            fail_on_unapproved_gates=fail_on_unapproved_gates,
            allow_partial_coverage=allow_partial_coverage, expected_head=expected_head,
        )
        service = ReportService.from_environment()
        detail, ledger = load_report(report_id_or_json, service)
        decision = evaluate_gate(detail.report, policy, ledger)
        if sarif_output is not None:
            write_output(
                sarif_output, json.dumps(sarif_document(detail.report), indent=2) + "\n",
                scanned_repository=detail.report.repository_id,
                excluded=service.output_exclusions(detail.report),
            )
    except (OSError, ValueError, typer.Exit) as exc:
        typer.echo("Could not evaluate the comparison or write the SARIF output.", err=True)
        raise typer.Exit(2) from exc
    typer.echo(decision.model_dump_json(indent=2))
    if not decision.passed:
        raise typer.Exit(1)


@app.command()
def sarif(
    report_id_or_json: str, *, output: Annotated[Path, typer.Option()],
) -> None:
    """Write SARIF 2.1.0 results with repository-relative evidence locations."""
    try:
        service = ReportService.from_environment()
        detail, _ = load_report(report_id_or_json, service)
        write_output(
            output, json.dumps(sarif_document(detail.report), indent=2) + "\n",
            scanned_repository=detail.report.repository_id,
            excluded=service.output_exclusions(detail.report),
        )
    except (OSError, ValueError, typer.Exit) as exc:
        typer.echo("Could not read the comparison or write the SARIF output.", err=True)
        raise typer.Exit(2) from exc
