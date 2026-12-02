"""Disposable, repository-scoped SQLite cache and immutable report storage."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import FileDelta

_VERSION = 1
_FINGERPRINT = "raw-diff-v1-all-parents"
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


class HistoryIndex:
    def __init__(self, path: Path, reader: GitReader) -> None:
        self.path = path.resolve()
        self.reader = reader
        if any(self.path.is_relative_to(p.resolve()) for p in (reader.root, reader.git_dir)):
            raise HistoryError("History database must be outside the scanned repository")

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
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
        shallow = self.reader.shallow
        with closing(self._connect()) as db, db:
            previous = db.execute(
                "SELECT tip, fingerprint, complete FROM checkpoints WHERE ref=?", (ref,)
            ).fetchone()
            since = None
            if previous and previous[1:] == (_FINGERPRINT, 1) and not shallow:
                try:
                    if self.reader.compare(previous[0], tip).merge_base_sha == previous[0]:
                        since = previous[0]
                except HistoryError:
                    pass  # Missing or divergent checkpoint: rebuild from the requested tip.
            commits = self.reader.reachable(tip, since)
            available = set(commits) if shallow else None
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
                    if parent is not None and available is not None and parent not in available:
                        continue
                    diffs = self.reader.diff(sha, parent)
                    db.executemany(
                        "INSERT INTO file_diffs VALUES (?,?,?,?,?)",
                        (
                            (ref, sha, parent or "", n, d.model_dump_json())
                            for n, d in enumerate(diffs)
                        ),
                    )
            db.execute("UPDATE checkpoints SET complete=? WHERE ref=?", (not shallow, ref))
        return tip, len(commits), not shallow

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

    def save_report(self, report_id: str, payload: str, expires_at: int) -> None:
        document = json.loads(payload)
        if (
            not isinstance(document, dict)
            or document.get("schema_version") != "1.0"
            or document.get("report_id") != report_id
        ):
            raise HistoryError("Unsupported report version or mismatched report ID")
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO reports VALUES (?,?,?)", (report_id, expires_at, payload))

    def load_report(self, report_id: str, now: int) -> str | None:
        with closing(self._connect(read_only=True)) as db:
            row = db.execute(
                "SELECT payload FROM reports WHERE report_id=? AND expires_at>?", (report_id, now)
            ).fetchone()
        if row is None:
            return None
        if json.loads(row[0]).get("schema_version") != "1.0":
            raise HistoryError("Unsupported report version")
        return str(row[0])
