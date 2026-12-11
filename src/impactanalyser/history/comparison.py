"""Shared read-only comparison used by the CLI and local application."""

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from impactanalyser.history.alterations import safe_additions
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.index import HistoryIndex, repository_id
from impactanalyser.history.ml_skew import detect_ml_skew
from impactanalyser.history.models import (
    BlastRadius,
    CompareReport,
    Comparison,
    ImpactFinding,
    RevisionParseFailure,
)
from impactanalyser.history.snapshot import read_snapshot
from impactanalyser.history.working_tree import working_snapshot


def compare_repository(
    reader: GitReader,
    base: str,
    head: str | None,
    *,
    include_graph: bool = True,
    languages: Collection[str] | None = None,
    working_tree: bool = False,
) -> CompareReport:
    digest = None
    if working_tree:
        if head is not None:
            raise HistoryError("A head ref cannot be combined with a working-tree preview")
        base_sha = reader.resolve(base)
        resolved = Comparison(
            requested_base=base, requested_head="WORKING_TREE", base_tip_sha=base_sha,
            merge_base_sha=base_sha, head_sha=None, branch=None, comparison_policy="explicit_base",
        )
        head_snapshot, files, digest = working_snapshot(reader, base_sha, languages=languages)
    else:
        resolved = reader.compare(base, head or "HEAD")
        assert resolved.head_sha is not None
        files = reader.diff(resolved.head_sha, resolved.merge_base_sha)
        head_snapshot = read_snapshot(reader, resolved.head_sha, languages=languages)
    renames = {d.old_path: d.new_path for d in files if d.kind == "R" and d.old_path and d.new_path}
    base_snapshot = read_snapshot(reader, resolved.merge_base_sha, languages=languages)
    graph = BlastRadius(nodes=[], edges=[], paths=[]) if include_graph else None
    findings, issues = compare_sources(base_snapshot, head_snapshot, renames, blast_radius=graph)
    impact_findings = [ImpactFinding.model_validate(finding) for finding in findings]
    detect_ml_skew(base_snapshot, head_snapshot, impact_findings, graph)
    scoped = any(issue.rule_id == "snapshot.language_scope" for issue in issues)
    return CompareReport(
        **resolved.model_dump(),
        comparison_mode="working_tree" if working_tree else "committed",
        working_tree_digest=digest,
        preview_note=(
            "Working-tree preview. Release sign-off requires a committed comparison."
            if working_tree else None
        ),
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
    if report.comparison_mode == "working_tree" and any(
        index.resolve().is_relative_to(root.resolve())
        for root in (reader.root, reader.git_dir, reader.common_dir)
    ):
        raise HistoryError("The preview report store must be outside the scanned checkout")
    HistoryIndex(index, reader).save_report(
        str(report.report_id),
        report.as_json(),
        int((report.created_at + timedelta(days=30)).timestamp()),
        options=options,
        detail_payload=detail_payload,
    )
