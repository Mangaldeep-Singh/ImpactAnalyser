"""Retrieve source context only from report-scoped Git paths."""

import json
import re
from difflib import unified_diff
from itertools import islice
from typing import Literal

from pydantic import Field

from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import CompareReport, HistoryRecord
from impactanalyser.history.working_tree import capture_working_tree, source_path
from impactanalyser.languages.registry import REGULAR_MODES

_MAX_BLOB = 1_000_000
_MAX_DIFF_LINES = 160
_MAX_LINE_LENGTH = 2_000
_CELL = re.compile(r"(.+\.ipynb)#cell-([1-9]\d{0,7})\Z", re.IGNORECASE)
_HUNK = re.compile(r"^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@$")


class ContextLine(HistoryRecord):
    line: int = Field(ge=1)
    text: str


class EvidenceContext(HistoryRecord):
    path: str
    revision: Literal["base", "head"]
    status: Literal["available", "missing", "unavailable"]
    lines: list[ContextLine] = Field(default_factory=list)


class EvidenceDiff(HistoryRecord):
    base: EvidenceContext
    head: EvidenceContext
    diff: str
    truncated: bool


def _allowed_paths(report: CompareReport) -> set[str]:
    paths = {
        path for delta in report.files for path in (delta.old_path, delta.new_path) if path
    }
    for finding in report.findings:
        paths.update(span.file for span in finding.evidence)
        if finding.writer:
            paths.add(finding.writer.evidence.file)
    if report.graph:
        paths.update(node.file for node in report.graph.nodes)
        for edge in report.graph.edges:
            paths.update(span.file for span in edge.evidence)
    paths.update(span.file for span in report.safe_additions)
    return paths


def _read(reader: GitReader, sha: str, path: str) -> str | None:
    entry = next((item for item in reader.tree_files(sha, path=path) if item[0] == path), None)
    if entry is None:
        return None
    _, mode, oid, size = entry
    if mode not in REGULAR_MODES or size > _MAX_BLOB:
        raise HistoryError("Source blob is not regular or exceeds the context byte limit")
    data = reader.raw_blob(oid)
    if b"\0" in data:
        raise HistoryError("Source blob is binary")
    return data.decode("utf-8-sig")


def _lines(source: str, cell: int | None) -> list[str]:
    if cell is not None:
        try:
            body = json.loads(source)["cells"][cell - 1]["source"]
            source = body if isinstance(body, str) else "".join(body)
        except (ValueError, IndexError, TypeError, KeyError, RecursionError) as exc:
            raise HistoryError("Notebook cell is unavailable") from exc
    return source.splitlines()


def evidence_diff(
    reader: GitReader, report: CompareReport, path: str, line: int = 1, radius: int = 5,
) -> EvidenceDiff:
    if path not in _allowed_paths(report):
        raise HistoryError("Path is outside this report's evidence and changed files")
    if not 1 <= line <= 10_000_000 or not 0 <= radius <= 20:
        raise HistoryError("Source context line or radius is outside the supported range")
    match = _CELL.fullmatch(path)
    file = str(source_path(match[1] if match else path))
    cell = int(match[2]) if match else None
    delta = next((row for row in report.files if file in (row.old_path, row.new_path)), None)
    old = delta.old_path if delta else file
    new = delta.new_path if delta else file
    for candidate in (old, new):
        if candidate:
            source_path(candidate)
    working: dict[str, str] | None = None
    if report.head_sha is None:
        working, issues, _, digest = capture_working_tree(reader, report.merge_base_sha)
        if digest != report.working_tree_digest:
            raise HistoryError("Working tree has changed since the preview. Run another comparison")
        if new in {item.file for item in issues}:
            working = None

    def side(
        name: str | None, revision: Literal["base", "head"], sha: str | None,
    ) -> tuple[EvidenceContext, list[str] | None]:
        context_path = (name or file) + (f"#cell-{cell}" if cell else "")
        if name is None:
            return EvidenceContext(path=context_path, revision=revision, status="missing"), []
        try:
            if sha is None and working is None:
                raise HistoryError("Working-tree evidence was unavailable during capture")
            source = _read(reader, sha, name) if sha is not None else (working or {}).get(name)
            if source is None:
                return EvidenceContext(path=context_path, revision=revision, status="missing"), []
            lines = _lines(source, cell)
        except (HistoryError, OSError, UnicodeError):
            return EvidenceContext(path=context_path, revision=revision, status="unavailable"), None
        start = max(1, line - radius)
        end = min(len(lines), line + radius)
        return EvidenceContext(
            path=context_path, revision=revision, status="available",
            lines=[
                ContextLine(line=index, text=lines[index - 1][:_MAX_LINE_LENGTH])
                for index in range(start, end + 1)
            ],
        ), lines

    base, before = side(old, "base", report.merge_base_sha)
    head, after = side(new, "head", report.head_sha)
    if before is None or after is None:
        return EvidenceDiff(base=base, head=head, diff="", truncated=False)
    windowed = max(len(before), len(after)) > 600
    start = max(0, line - 81) if windowed else 0
    if windowed:
        before = before[start:line + 80]
        after = after[start:line + 80]
    diff = list(islice(
        unified_diff(before, after, base.path, head.path, n=radius, lineterm=""),
        _MAX_DIFF_LINES + 1,
    ))
    if start:
        diff = [
            f"@@ -{int(hunk[1]) + start}{hunk[2] or ''} "
            f"+{int(hunk[3]) + start}{hunk[4] or ''} @@"
            if (hunk := _HUNK.fullmatch(value)) else value
            for value in diff
        ]
    return EvidenceDiff(
        base=base, head=head,
        diff="\n".join(value[:_MAX_LINE_LENGTH] for value in diff[:_MAX_DIFF_LINES]),
        truncated=windowed or len(diff) > _MAX_DIFF_LINES
        or any(len(value) > _MAX_LINE_LENGTH for value in diff),
    )
