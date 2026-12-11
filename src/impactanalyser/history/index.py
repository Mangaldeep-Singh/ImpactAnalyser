"""Disposable, repository-scoped SQLite cache and immutable report storage."""

import hashlib
import json
import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from impactanalyser.governance import Signoff, SignoffRequest
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import CompareReport, FileDelta

if TYPE_CHECKING:
    from impactanalyser.history.source_query import SymbolHistory

_VERSION = 1
_FINGERPRINT = "raw-diff-v1-all-parents"
_REPORT_OPTIONS = """CREATE TABLE IF NOT EXISTS report_options (
    report_id TEXT PRIMARY KEY NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    synthesis INTEGER NOT NULL, plan INTEGER NOT NULL, verification INTEGER NOT NULL)"""
_REPORT_DETAILS = """CREATE TABLE IF NOT EXISTS report_details (
    report_id TEXT PRIMARY KEY NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    payload TEXT NOT NULL)"""
_REPORT_ORIGINS = """CREATE TABLE IF NOT EXISTS report_origins (
    report_id TEXT PRIMARY KEY NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    checkout TEXT NOT NULL)"""
_SIGNOFFS = """CREATE TABLE IF NOT EXISTS gate_signoffs (
    sequence INTEGER PRIMARY KEY, report_id TEXT NOT NULL, gate_id TEXT NOT NULL,
    repository_id TEXT NOT NULL, merge_base_sha TEXT NOT NULL, head_sha TEXT NOT NULL,
    reviewer TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),
    rationale TEXT NOT NULL, ticket_ref TEXT, created_at TEXT NOT NULL)"""
_DDL = (
    "CREATE TABLE repository (id TEXT PRIMARY KEY NOT NULL)",
    "CREATE TABLE commits (sha TEXT PRIMARY KEY NOT NULL, payload TEXT NOT NULL)",
    """CREATE TABLE checkpoints (
        ref TEXT PRIMARY KEY NOT NULL, tip TEXT NOT NULL, fingerprint TEXT NOT NULL,
        complete INTEGER NOT NULL)""",
    """CREATE TABLE reachability (
        ref TEXT NOT NULL REFERENCES checkpoints(ref), sha TEXT NOT NULL REFERENCES commits(sha),
        PRIMARY KEY (ref, sha))""",
    """CREATE TABLE file_diffs (
        ref TEXT NOT NULL, sha TEXT NOT NULL, parent TEXT NOT NULL,
        ordinal INTEGER NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY (ref, sha, parent, ordinal),
        FOREIGN KEY (ref, sha) REFERENCES reachability(ref, sha) ON DELETE CASCADE)""",
    """CREATE TABLE reports (
        report_id TEXT PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL, payload TEXT NOT NULL)""",
)


def repository_id(reader: GitReader) -> str:
    return hashlib.sha256(str(reader.git_dir.resolve()).encode()).hexdigest()


def _validate_payload(report_id: str, payload: str) -> CompareReport:
    try:
        document = json.loads(payload)
    except ValueError as exc:
        raise HistoryError("Invalid history report JSON") from exc
    if not isinstance(document, dict) or document.get("schema_version") != "1.0":
        raise HistoryError("Unsupported report version")
    if document.get("report_id") != report_id:
        raise HistoryError("Mismatched report ID")
    try:
        report = CompareReport.model_validate(document)
    except ValidationError as exc:
        raise HistoryError("Invalid history report envelope") from exc
    if str(report.report_id) != report_id:
        raise HistoryError("Invalid history report ID")
    return report


def _check_aliases(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        target = path.with_name(path.name + suffix)
        if target.is_symlink() or (
            target.exists()
            and (target.stat().st_nlink > 1 or not stat.S_ISREG(target.stat().st_mode))
        ):
            raise HistoryError("History database and sidecars must not be filesystem aliases")


@dataclass(frozen=True)
class StoredComparison:
    payload: str
    report: CompareReport
    options: tuple[bool, bool, bool] = (False, False, False)
    detail_payload: str | None = None
    checkout: str | None = None


class ReportArchive:
    """Read the same SQLite reports as HistoryIndex without opening a checkout."""

    def __init__(self, path: Path) -> None:
        self.path = path.absolute()

    def _connect(self, *, write: bool = False) -> sqlite3.Connection:
        _check_aliases(self.path)
        mode = "rw" if write else "ro"
        db = sqlite3.connect(self.path.as_uri() + f"?mode={mode}", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA user_version").fetchone()[0] != _VERSION:
                raise HistoryError("Unsupported history database schema version")
            return db
        except (HistoryError, sqlite3.Error):
            db.close()
            raise

    def lookup(self, report_id: str, now: int) -> StoredComparison | None:
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT payload FROM reports WHERE report_id=? AND expires_at>?", (report_id, now)
            ).fetchone()
            if row is None:
                return None
            payload = str(row[0])
            report = self._validate(db, report_id, payload)
            options = (False, False, False)
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_options'"
            ).fetchone():
                flags = db.execute(
                    "SELECT synthesis,plan,verification FROM report_options WHERE report_id=?",
                    (report_id,),
                ).fetchone()
                if flags:
                    options = bool(flags[0]), bool(flags[1]), bool(flags[2])
            detail = None
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_details'"
            ).fetchone():
                detail = db.execute(
                    "SELECT payload FROM report_details WHERE report_id=?", (report_id,)
                ).fetchone()
            origin = None
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_origins'"
            ).fetchone():
                origin = db.execute(
                    "SELECT checkout FROM report_origins WHERE report_id=?", (report_id,)
                ).fetchone()
            return StoredComparison(
                payload, report, options, str(detail[0]) if detail else None,
                str(origin[0]) if origin else None,
            )

    def signoffs(self, report: CompareReport) -> list[Signoff]:
        with closing(self._connect()) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gate_signoffs'"
            ).fetchone():
                return []
            rows = db.execute(
                "SELECT * FROM gate_signoffs WHERE report_id=? AND repository_id=? "
                "AND merge_base_sha=? AND head_sha=? ORDER BY sequence",
                (str(report.report_id), report.repository_id, report.merge_base_sha,
                 report.head_sha),
            )
            names = [column[0] for column in rows.description]
            return [Signoff.model_validate(dict(zip(names, row, strict=True))) for row in rows]

    def record_signoff(
        self, report: CompareReport, request: SignoffRequest, now: datetime,
    ) -> None:
        if report.head_sha is None:
            raise HistoryError("Working-tree previews cannot receive sign-off")
        with closing(self._connect(write=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM reports WHERE report_id=? AND expires_at>?",
                (str(report.report_id), int(now.timestamp())),
            ).fetchone()
            if row is None or self._validate(db, str(report.report_id), row[0]) != report:
                raise HistoryError("The stored report is no longer available for sign-off")
            db.execute(_SIGNOFFS)
            db.execute(
                "INSERT INTO gate_signoffs (report_id,gate_id,repository_id,merge_base_sha,"
                "head_sha,reviewer,decision,rationale,ticket_ref,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(report.report_id), request.gate_id, report.repository_id,
                 report.merge_base_sha, report.head_sha, request.reviewer, request.decision,
                 request.rationale, request.ticket_ref, now.isoformat()),
            )

    def list_reports(self, now: int, limit: int) -> list[CompareReport]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT report_id,payload FROM reports WHERE expires_at>? "
                "ORDER BY expires_at DESC,report_id LIMIT ?",
                (now, limit),
            )
            return [self._validate(db, str(report_id), str(payload)) for report_id, payload in rows]

    @staticmethod
    def _validate(db: sqlite3.Connection, report_id: str, payload: str) -> CompareReport:
        report = _validate_payload(report_id, payload)
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='repository'"
        ).fetchone() and db.execute("SELECT id FROM repository").fetchone() != (
            report.repository_id,
        ):
            raise HistoryError("History report belongs to a different repository")
        return report


class HistoryIndex:
    def __init__(self, path: Path, reader: GitReader) -> None:
        self.path = path.parent.resolve() / path.name
        self.reader = reader
        roots = (reader.root, reader.git_dir, reader.common_dir)
        if any(self.path.is_relative_to(p.resolve()) for p in roots):
            raise HistoryError("History database must be outside the scanned repository")

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        _check_aliases(self.path)
        uri = self.path.as_uri() + ("?mode=ro" if read_only else "?mode=rwc")
        db = sqlite3.connect(uri, uri=True)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if not read_only:
                db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (
                version == 0
                and not read_only
                and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            ):
                for statement in _DDL:
                    db.execute(statement)
                db.execute("INSERT INTO repository VALUES (?)", (repository_id(self.reader),))
                db.execute(f"PRAGMA user_version={_VERSION}")
            elif version != _VERSION:
                raise HistoryError("Unsupported history database schema version")
            if db.execute("SELECT id FROM repository").fetchone() != (repository_id(self.reader),):
                raise HistoryError("History database belongs to a different repository")
        except (HistoryError, sqlite3.Error):
            db.close()
            raise
        return db

    def refresh(self, ref: str) -> tuple[str, int, bool]:
        """Advance a full checkpoint or rebuild the selected ref atomically."""
        tip = self.reader.resolve(ref)
        boundaries = self.reader.shallow_boundaries()
        with closing(self._connect()) as db, db:
            previous = db.execute(
                "SELECT tip, fingerprint, complete FROM checkpoints WHERE ref=?", (ref,)
            ).fetchone()
            since = None
            if previous and previous[1:] == (_FINGERPRINT, 1) and not boundaries:
                try:
                    if self.reader.compare(previous[0], tip).merge_base_sha == previous[0]:
                        since = previous[0]
                except HistoryError:
                    pass  # Missing or divergent checkpoint: rebuild from the requested tip.
            commits = self.reader.reachable(tip, since)
            complete = not boundaries.intersection(commits)
            db.execute(
                """INSERT INTO checkpoints VALUES (?,?,?,0) ON CONFLICT(ref) DO UPDATE SET
                tip=excluded.tip, fingerprint=excluded.fingerprint, complete=0""",
                (ref, tip, _FINGERPRINT),
            )
            if since is None:
                db.execute("DELETE FROM reachability WHERE ref=?", (ref,))
            for sha in commits:
                rev = self.reader.revision(sha)
                db.execute(
                    "INSERT OR IGNORE INTO commits VALUES (?,?)", (sha, rev.model_dump_json())
                )
                db.execute("INSERT OR IGNORE INTO reachability VALUES (?,?)", (ref, sha))
                for parent in rev.parents or (None,):
                    if parent is not None and sha in boundaries:
                        continue
                    diffs = self.reader.diff(sha, parent)
                    db.executemany(
                        "INSERT INTO file_diffs VALUES (?,?,?,?,?)",
                        (
                            (ref, sha, parent or "", n, d.model_dump_json())
                            for n, d in enumerate(diffs)
                        ),
                    )
            db.execute("UPDATE checkpoints SET complete=? WHERE ref=?", (complete, ref))
        return tip, len(commits), complete

    def changes(self, ref: str, *, expected_tip: str | None = None) -> list[FileDelta]:
        with closing(self._connect(read_only=True)) as db:
            db.execute("BEGIN")
            tip = db.execute("SELECT tip FROM checkpoints WHERE ref=?", (ref,)).fetchone()
            if expected_tip is not None and tip != (expected_tip,):
                raise HistoryError("History checkpoint changed during the query")
            rows = db.execute(
                """SELECT payload FROM file_diffs WHERE ref=? ORDER BY sha,parent,ordinal""",
                (ref,),
            )
            return [FileDelta.model_validate_json(row[0]) for row in rows]

    def save_report(
        self,
        report_id: str,
        payload: str,
        expires_at: int,
        *,
        options: tuple[bool, bool, bool] | None = None,
        detail_payload: str | None = None,
    ) -> None:
        report = _validate_payload(report_id, payload)
        if report.repository_id != repository_id(self.reader):
            raise HistoryError("History report belongs to a different repository")
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO reports VALUES (?,?,?)", (report_id, expires_at, payload))
            db.execute(_REPORT_ORIGINS)
            db.execute(
                "INSERT INTO report_origins VALUES (?,?)", (report_id, str(self.reader.root))
            )
            if options is not None:
                db.execute(_REPORT_OPTIONS)
                db.execute("INSERT INTO report_options VALUES (?,?,?,?)", (report_id, *options))
            if detail_payload is not None:
                db.execute(_REPORT_DETAILS)
                db.execute("INSERT INTO report_details VALUES (?,?)", (report_id, detail_payload))

    def symbol_history(
        self,
        ref: str,
        symbol: str,
        *,
        path: str | None = None,
        since: float | None = None,
        until: float | None = None,
    ) -> "SymbolHistory":
        """Materialize source-derived records for this ref and read one consistent generation."""
        from impactanalyser.history.source_query import indexed_history

        tip, _, complete = self.refresh(ref)
        with closing(self._connect()) as db, db:
            return indexed_history(self.reader, db, ref, tip, complete, symbol, path, since, until)

    def load_report(self, report_id: str, now: int) -> str | None:
        with closing(self._connect(read_only=True)) as db:
            row = db.execute(
                "SELECT payload FROM reports WHERE report_id=? AND expires_at>?", (report_id, now)
            ).fetchone()
        if row is None:
            return None
        payload = str(row[0])
        report = _validate_payload(report_id, payload)
        if report.repository_id != repository_id(self.reader):
            raise HistoryError("History report belongs to a different repository")
        return payload

    def prune_expired_reports(self, *, now: int | None = None) -> int:
        """Remove expired reports and their detail rows, retaining the sign-off audit."""
        if not self.path.is_file():
            raise HistoryError("History database does not exist")
        cutoff = int(datetime.now(UTC).timestamp()) if now is None else now
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM reports WHERE expires_at<=?", (cutoff,)).rowcount
