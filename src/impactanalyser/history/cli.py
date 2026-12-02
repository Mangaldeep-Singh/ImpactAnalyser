"""History commands over local revision objects."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

import typer
from pydantic import BaseModel

from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex, repository_id
from impactanalyser.history.models import BlameLine, FileDelta, Revision

app = typer.Typer(no_args_is_help=True, help="Inspect local Git history.")


class Format(StrEnum):
    json = "json"
    text = "text"


class Parents(StrEnum):
    first = "first"
    all = "all"


class Report(BaseModel):
    schema_version: str = "1.0"
    evidence_kind: str = "history"
    coverage: str = "complete"
    diagnostics: list[str]
    files: list[FileDelta]
    head_sha: str
    revision: Revision | None = None
    blame: list[BlameLine] | None = None
    report_id: str | None = None
    created_at: datetime | None = None
    repository_id: str | None = None
    branch: str | None = None
    requested_base: str | None = None
    requested_head: str | None = None
    base_tip_sha: str | None = None
    merge_base_sha: str | None = None
    comparison_policy: str | None = None
    findings: tuple[()] | None = None
    change_frequency: dict[str, int] | None = None

    def as_json(self, *, indent: int | None = None) -> str:
        required = self.model_fields_set | {"schema_version", "evidence_kind", "coverage"}
        return self.model_dump_json(
            indent=indent,
            exclude=set(type(self).model_fields) - required,
        )


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (HistoryError, OSError, sqlite3.Error) as exc:
        message = str(exc) if isinstance(exc, HistoryError) else "Local history operation failed"
        typer.echo(message, err=True)
        raise typer.Exit(1) from exc


def _emit(report: Report, format: Format) -> None:
    if format == Format.json:
        typer.echo(report.as_json(indent=2))
        return
    typer.echo(f"{report.head_sha} ({report.coverage})")
    for delta in report.files:
        name = delta.new_path or delta.old_path
        typer.echo(f"{delta.kind} {name} [{delta.parent or 'root'}]")
    for line in report.blame or []:
        typer.echo(f"{line.line}: {line.sha} {line.origin_path}:{line.origin_line}")
    for diagnostic in report.diagnostics:
        typer.echo(diagnostic)


@app.command()
def compare(
    head: str,
    base: str = "main",
    repo: Path = Path("."),
    format: Format = Format.text,
    index: Path | None = None,
) -> None:
    """Compare a local tip with its unique merge base."""
    with _errors():
        reader = GitReader(repo)
        resolved = reader.compare(base, head)
        now = datetime.now(UTC)
        report = Report(
            **resolved.model_dump(),
            files=reader.diff(resolved.head_sha, resolved.merge_base_sha),
            report_id=str(uuid4()),
            created_at=now,
            repository_id=repository_id(reader),
            findings=(),
            coverage="partial",
            diagnostics=["source_impact_not_analyzed"],
        )
        if index is not None:
            assert report.report_id is not None
            HistoryIndex(index, reader).save_report(
                report.report_id,
                report.as_json(),
                int((now + timedelta(days=30)).timestamp()),
            )
        _emit(report, format)


@app.command()
def commit(
    sha: str,
    repo: Path = Path("."),
    parents: Parents = Parents.first,
    format: Format = Format.text,
    blame: str | None = None,
) -> None:
    """Inspect parent-relative changes in one local commit."""
    with _errors():
        reader = GitReader(repo)
        revision = reader.revision(sha)
        comparisons = revision.parents or (None,)
        files = []
        diagnostics = []
        for parent in comparisons[:1] if parents == Parents.first else comparisons:
            try:
                files.extend(reader.diff(revision.sha, parent))
            except HistoryError:
                if not reader.shallow:
                    raise
                diagnostics.append(f"unavailable_parent:{parent}")
        attribution = reader.blame(revision.sha, blame) if blame is not None else None
        _emit(
            Report(
                head_sha=revision.sha,
                revision=revision,
                files=files,
                blame=attribution,
                diagnostics=diagnostics,
                coverage="partial" if diagnostics else "complete",
            ),
            format,
        )


@app.command()
def query(
    ref: str = "main",
    path: str | None = None,
    repo: Path = Path("."),
    format: Format = Format.text,
    index: Path | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    symbol: str | None = None,
) -> None:
    """Query reachable file changes, optionally updating a local SQLite index."""
    if since is not None and until is not None and since >= until:
        raise typer.BadParameter("--since must be earlier than --until")
    with _errors():
        if symbol is not None:
            raise HistoryError("Canonical symbol queries require source analysis")
        reader = GitReader(repo)
        if index is not None:
            store = HistoryIndex(index, reader)
            tip, _, complete = store.refresh(ref)
            files = store.changes(ref, expected_tip=tip)
        else:
            tip = reader.resolve(ref)
            complete = not reader.shallow
            files = []
            for sha in reader.reachable(tip):
                for parent in reader.revision(sha).parents or (None,):
                    try:
                        files.extend(reader.diff(sha, parent))
                    except HistoryError:
                        if complete:
                            raise
        if since is not None or until is not None:
            lower = since.replace(tzinfo=UTC).timestamp() if since is not None else float("-inf")
            upper = until.replace(tzinfo=UTC).timestamp() if until is not None else float("inf")
            eligible = {
                sha
                for sha in {d.child for d in files}
                if lower <= reader.revision(sha).timestamp < upper
            }
            files = [d for d in files if d.child in eligible]
        files = sorted(
            (d for d in files if path is None or path in (d.old_path, d.new_path)),
            key=lambda d: (d.child, d.parent or "", d.new_path or d.old_path or ""),
        )
        observed: dict[str, set[str]] = {}
        for delta in files:
            for name in (delta.old_path, delta.new_path):
                if name is not None and (path is None or name == path):
                    observed.setdefault(name, set()).add(delta.child)
        _emit(
            Report(
                head_sha=tip,
                files=files,
                coverage="complete" if complete else "partial",
                diagnostics=[] if complete else ["shallow_history"],
                change_frequency={name: len(observed[name]) for name in sorted(observed)},
            ),
            format,
        )
