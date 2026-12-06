"""Shared read-only comparison used by the CLI and local application."""

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from impactanalyser.history.alterations import safe_additions
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.index import HistoryIndex, repository_id
from impactanalyser.history.ml_skew import detect_ml_skew
from impactanalyser.history.models import (
    BlastRadius,
    CompareReport,
    ImpactFinding,
    RevisionParseFailure,
)
from impactanalyser.history.snapshot import read_snapshot


def compare_repository(
    reader: GitReader,
    base: str,
    head: str,
    *,
    include_graph: bool = True,
    languages: Collection[str] | None = None,
) -> CompareReport:
    resolved = reader.compare(base, head)
    files = reader.diff(resolved.head_sha, resolved.merge_base_sha)
    renames = {d.old_path: d.new_path for d in files if d.kind == "R" and d.old_path and d.new_path}
    base_snapshot = read_snapshot(reader, resolved.merge_base_sha, languages=languages)
    head_snapshot = read_snapshot(reader, resolved.head_sha, languages=languages)
    graph = BlastRadius(nodes=[], edges=[], paths=[]) if include_graph else None
    findings, issues = compare_sources(base_snapshot, head_snapshot, renames, blast_radius=graph)
    impact_findings = [ImpactFinding.model_validate(finding) for finding in findings]
    detect_ml_skew(base_snapshot, head_snapshot, impact_findings, graph)
    scoped = any(issue.rule_id == "snapshot.language_scope" for issue in issues)
    return CompareReport(
        **resolved.model_dump(),
        files=files,
        report_id=uuid4(),
        created_at=datetime.now(UTC),
        repository_id=repository_id(reader),
        findings=impact_findings,
        safe_additions=(
            safe_additions(base_snapshot, head_snapshot, files)
            if not impact_findings and not scoped
            else []
        ),
        coverage="partial" if issues else "complete",
        diagnostics=issues,
        graph=graph,
        parse_failures=[
            RevisionParseFailure.model_validate({"revision": side, **failure.model_dump()})
            for side, snapshot in (("base", base_snapshot), ("head", head_snapshot))
            for failure in snapshot.parse_failures
        ],
    )


def persist_comparison(
    report: CompareReport,
    reader: GitReader,
    index: Path,
    *,
    options: tuple[bool, bool, bool] | None = None,
    detail_payload: str | None = None,
) -> None:
    HistoryIndex(index, reader).save_report(
        str(report.report_id),
        report.as_json(),
        int((report.created_at + timedelta(days=30)).timestamp()),
        options=options,
        detail_payload=detail_payload,
    )
