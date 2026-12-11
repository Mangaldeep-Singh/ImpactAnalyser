"""Keep v1 archives readable across release generations and refuse future formats."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from uuid import UUID

import pytest

from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex, ReportArchive, repository_id


def test_release_reads_exact_legacy_v1_and_current_preview_payloads(repository, tmp_path):
    repo, base, head = repository
    reader = GitReader(repo)
    path = tmp_path / "legacy.sqlite"
    uid = str(UUID(int=1))
    original = json.dumps({
        "schema_version": "1.0", "report_id": uid, "requested_base": "base",
        "requested_head": "HEAD", "base_tip_sha": base, "merge_base_sha": base,
        "head_sha": head, "branch": "main", "repository_id": repository_id(reader),
        "created_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
        "coverage": "complete", "findings": [], "diagnostics": [],
    })
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE reports (report_id TEXT PRIMARY KEY,expires_at INTEGER,payload)")
        db.execute("INSERT INTO reports VALUES (?,?,?)", (uid, 100, original))
    archive = ReportArchive(path)
    archived = archive.lookup(uid, 50)
    assert archived is not None and archived.payload == original
    assert archived.checkout is None and archive.signoffs(archived.report) == []

    current_path = tmp_path / "current.sqlite"
    current = compare_repository(reader, "HEAD", None, working_tree=True)
    index = HistoryIndex(current_path, reader)
    index.save_report(str(current.report_id), current.as_json(), 100)
    restored = ReportArchive(current_path).lookup(str(current.report_id), 50)
    assert restored is not None and restored.report == current
    assert restored.checkout == str(reader.root) and restored.report.working_tree_digest
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE reports SET payload=?", (
            json.dumps({**json.loads(original), "schema_version": "2.0"}),
        ))
    current_bytes = path.read_bytes()
    with pytest.raises(HistoryError, match="Unsupported report version"):
        archive.lookup(uid, 50)
    assert path.read_bytes() == current_bytes
    with closing(sqlite3.connect(current_path)) as db, db:
        db.execute("PRAGMA user_version=99")
    current_bytes = current_path.read_bytes()
    with pytest.raises(HistoryError, match="Unsupported history database schema version"):
        ReportArchive(current_path).lookup(str(current.report_id), 50)
    assert current_path.read_bytes() == current_bytes
