"""Export stored reports or bounded report JSON from the command line."""

from collections.abc import Collection
from pathlib import Path
from typing import Annotated

import typer
from pydantic import RootModel

from impactanalyser.api.service import ReportDetail, ReportService, canonical_report_id, group_gates
from impactanalyser.export.executive import ExecutiveFormat, render_executive
from impactanalyser.governance import SignoffLedger
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.index import repository_id
from impactanalyser.history.models import CompareReport
from impactanalyser.migration.cli import _read
from impactanalyser.migration.planning import plan_migration


class _ReportInput(RootModel[CompareReport | ReportDetail]):
    pass


def load_report(
    value: str, service: ReportService,
) -> tuple[ReportDetail, SignoffLedger | None]:
    try:
        identity = canonical_report_id(value)
    except ValueError:
        payload = _read(Path(value), _ReportInput).root
        if isinstance(payload, ReportDetail):
            detail = payload
        else:
            plan = plan_migration(payload)
            detail = ReportDetail(
                report=payload, gates=group_gates(payload, plan), migration_plan=plan,
            )
        ledger = service.archived_signoffs(detail.report)
        if ledger is not None:
            detail = service.get(detail.report.report_id) or detail
        return detail, ledger
    stored = service.get(identity)
    if stored is None:
        raise ValueError("Report not found")
    return stored, service.signoffs(identity)


def write_output(
    path: Path, content: str, *, scanned_repository: str, excluded: Collection[Path] = (),
) -> None:
    target = path.parent.resolve() / path.name
    if any(part.casefold() == ".git" for part in target.parts) or any(
        (parent / "HEAD").is_file() and (
            (parent / "objects").is_dir() or (parent / "commondir").is_file()
        ) for parent in target.parents
    ):
        raise ValueError("Output must be outside Git metadata")
    if any(target.is_relative_to(root) for root in excluded) or any(
        (parent / ".git").exists() and repository_id(GitReader(parent)) == scanned_repository
        for parent in target.parents
    ):
        raise ValueError("Output must be outside the scanned checkout")
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def export_report(
    report_id_or_json: str,
    *,
    format: Annotated[ExecutiveFormat, typer.Option()],
    output: Annotated[Path, typer.Option()],
) -> None:
    """Write a standalone Markdown or HTML impact report to a new file."""
    try:
        service = ReportService.from_environment()
        detail, ledger = load_report(report_id_or_json, service)
        write_output(
            output, render_executive(detail, format, ledger),
            scanned_repository=detail.report.repository_id,
            excluded=service.output_exclusions(detail.report),
        )
    except (OSError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Could not create the output file"
        typer.echo(message, err=True)
        raise typer.Exit(1) from exc
