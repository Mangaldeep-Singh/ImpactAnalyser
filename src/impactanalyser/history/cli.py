"""History commands over local revision objects."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel

from impactanalyser.history.comparison import compare_repository, persist_comparison
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex
from impactanalyser.history.models import (
    BlameLine,
    Diagnostic,
    FileDelta,
    Revision,
    SourceFindingEvidence,
)
from impactanalyser.history.source_query import query_symbol
from impactanalyser.languages.registry import validate_languages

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
    diagnostics: list[Diagnostic]
    files: list[FileDelta]
    head_sha: str | None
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
    comparison_mode: str | None = None
    working_tree_digest: str | None = None
    findings: list[dict[str, object]] | None = None
    safe_additions: list[SourceFindingEvidence] | None = None
    change_frequency: dict[str, int] | None = None

    def as_json(self, *, indent: int | None = None) -> str:
        required = self.model_fields_set | {"schema_version", "evidence_kind", "coverage"}
        if self.findings is not None:
            required.discard("evidence_kind")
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
    identity = report.head_sha
    if report.comparison_mode == "working_tree":
        typer.echo("Working-tree preview. Release sign-off requires a committed comparison.")
        identity = report.working_tree_digest
    typer.echo(f"{identity} ({report.coverage})")
    for delta in report.files:
        name = delta.new_path or delta.old_path
        typer.echo(f"{delta.kind} {name} [{delta.parent or 'root'}]")
    for finding in report.findings or []:
        typer.echo(f"{finding['certainty']} {finding['consumer_id']} -> {finding['target_id']}")
    for line in report.blame or []:
        typer.echo(f"{line.line}: {line.sha} {line.origin_path}:{line.origin_line}")
    for diagnostic in report.diagnostics:
        typer.echo(f"{diagnostic.rule_id}: {diagnostic.reason}")


@app.command()
def compare(
    head: Annotated[str | None, typer.Argument()] = None,
    base: str = "main",
    repo: Path = Path("."),
    format: Format = Format.text,
    index: Path | None = None,
    working_tree: bool = False,
    languages: Annotated[
        list[str] | None, typer.Option(help="Language keys, comma-separated or repeated."),
    ] = None,
) -> None:
    """Compare committed revisions or preview the current working tree against a base ref."""
    if working_tree == (head is not None):
        raise typer.BadParameter("Provide a head ref or --working-tree")
    selected = None
    if languages is not None:
        try:
            selected = validate_languages(
                [key.strip() for value in languages for key in value.split(",")]
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--languages") from exc
    with _errors():
        reader = GitReader(repo)
        report = compare_repository(
            reader, base, head, languages=selected, working_tree=working_tree,
        )
        if index is not None:
            persist_comparison(report, reader, index)
        if format == Format.json:
            typer.echo(report.as_json(indent=2))
        else:
            _emit(Report.model_validate(report.model_dump(mode="json", exclude={"graph"})), format)


@app.command()
def prune(
    index: Annotated[Path, typer.Option(help="Path to an existing external history database.")],
    repo: Path = Path("."),
) -> None:
    """Remove expired reports from the local history database."""
    with _errors():
        count = HistoryIndex(index, GitReader(repo)).prune_expired_reports()
    typer.echo(f"Expired reports pruned: {count}")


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
        boundary = revision.sha in reader.shallow_boundaries()
        for parent in comparisons[:1] if parents == Parents.first else comparisons:
            if boundary and parent is not None:
                diagnostics.append(
                    Diagnostic(
                        rule_id="unavailable_parent",
                        reason=f"Parent {parent} could not be examined.",
                        revision="head",
                    )
                )
            else:
                files.extend(reader.diff(revision.sha, parent))
        attribution = None
        if blame is not None:
            try:
                attribution = reader.blame(revision.sha, blame)
            except HistoryError:
                diagnostics.append(
                    Diagnostic(
                        rule_id="blame_unavailable",
                        reason="Requested blame is unavailable.",
                        revision="head",
                        file=blame,
                    )
                )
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
        reader = GitReader(repo)
        if symbol is not None:
            typer.echo(
                query_symbol(
                    reader,
                    ref,
                    symbol,
                    index=index,
                    path=path,
                    since=since,
                    until=until,
                    as_json=format == Format.json,
                )
            )
            return
        if index is not None:
            store = HistoryIndex(index, reader)
            tip, _, complete = store.refresh(ref)
            files = store.changes(ref, expected_tip=tip)
        else:
            tip = reader.resolve(ref)
            commits = reader.reachable(tip)
            boundaries = reader.shallow_boundaries().intersection(commits)
            complete = not boundaries
            files = []
            for sha in commits:
                for parent in reader.revision(sha).parents or (None,):
                    if parent is None or sha not in boundaries:
                        files.extend(reader.diff(sha, parent))
        if since is not None or until is not None:
            lower = since.replace(tzinfo=UTC).timestamp() if since is not None else float("-inf")
            upper = until.replace(tzinfo=UTC).timestamp() if until is not None else float("inf")
            eligible = {
                sha
                for sha in {d.child for d in files}
                if sha is not None and lower <= reader.revision(sha).timestamp < upper
            }
            files = [d for d in files if d.child in eligible]
        files = sorted(
            (d for d in files if path is None or path in (d.old_path, d.new_path)),
            key=lambda d: (d.child, d.parent or "", d.new_path or d.old_path or ""),
        )
        observed: dict[str, set[str]] = {}
        for delta in files:
            for name in (delta.old_path, delta.new_path):
                if name is not None and delta.child is not None and (path is None or name == path):
                    observed.setdefault(name, set()).add(delta.child)
        _emit(
            Report(
                head_sha=tip,
                files=files,
                coverage="complete" if complete else "partial",
                diagnostics=[]
                if complete
                else [
                    Diagnostic(
                        rule_id="shallow_history",
                        reason="History may omit unavailable parents.",
                    )
                ],
                change_frequency={name: len(observed[name]) for name in sorted(observed)},
            ),
            format,
        )
