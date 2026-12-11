import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest
from conftest import git
from test_git_history import snapshot
from typer.testing import CliRunner

from impactanalyser.cli.main import app
from impactanalyser.governance import SignoffRequest
from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex, ReportArchive, repository_id


def test_prune_expired_report_bundle_preserves_live_rows_and_audit(repository, tmp_path):
    reader = GitReader(repository[0])
    path = tmp_path / "reports.sqlite"
    index = HistoryIndex(path, reader)
    expired, live = (compare_repository(reader, "base", "HEAD") for _ in range(2))
    for report, expiry in ((expired, 10), (live, 11)):
        index.save_report(str(report.report_id), report.as_json(), expiry,
                          options=(True, False, False), detail_payload="{}")
    archive = ReportArchive(path)
    archive.record_signoff(expired, SignoffRequest(
        gate_id="/diagnostics/0", reviewer="reviewer", decision="approved", rationale="Reviewed",
    ), datetime.fromtimestamp(9, UTC))
    assert index.prune_expired_reports(now=10) == 1
    assert index.prune_expired_reports(now=10) == 0
    assert archive.lookup(str(expired.report_id), 0) is None
    assert archive.lookup(str(live.report_id), 10).report == live
    assert len(archive.signoffs(expired)) == 1
    with closing(sqlite3.connect(path)) as db:
        for table in ("reports", "report_options", "report_details", "report_origins"):
            assert db.execute(f"SELECT report_id FROM {table}").fetchall() == [
                (str(live.report_id),),
            ]
        db.execute("PRAGMA user_version=99")
    before = path.read_bytes()
    with pytest.raises(HistoryError, match="Unsupported"):
        index.prune_expired_reports(now=20)
    assert path.read_bytes() == before


def test_index_incremental_and_diverged(repository, tmp_path):
    repo, base, head = repository
    reader = GitReader(repo)
    store = HistoryIndex(tmp_path / "index.sqlite", reader)
    assert store.refresh("main") == (head, 2, True)
    assert len(store.changes("main")) == 4
    assert store.refresh("main") == (head, 0, True)
    git(repo, "switch", "--detach", base)
    git(repo, "branch", "-f", "main", base)
    assert store.refresh("main") == (base, 1, True)
    assert {delta.child for delta in store.changes("main")} == {base}
    git(repo, "switch", "main")
    (repo / "new.txt").write_text("new\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "advance")
    assert store.refresh("main") == (reader.resolve("HEAD"), 1, True)


def test_report_roundtrip_and_version(repository, tmp_path):
    repo, _, _ = repository
    reader = GitReader(repo)
    path = tmp_path / "index.sqlite"
    store = HistoryIndex(path, reader)
    report_id = "00000000-0000-4000-8000-000000000001"
    payload = json.dumps(
        {
            **reader.compare("base", "HEAD").model_dump(),
            "schema_version": "1.0",
            "report_id": report_id,
            "repository_id": repository_id(reader),
            "created_at": "2026-12-02T00:00:00Z",
            "coverage": "partial",
            "findings": [],
            "diagnostics": [],
        }
    )
    store.save_report(report_id, payload, 10)
    assert store.load_report(report_id, 9) == payload
    valid_evidence = {
        "revision": "base",
        "file": "schema.sql",
        "line": 2,
        "snippet": "id text",
        "rule_id": "schema.declaration",
    }
    finding = {
        "rule_id": "test",
        "target_id": "pg://public/t/column/id",
        "consumer_id": "py://app:load",
        "certainty": "confirmed",
        "confidence": 1,
        "evidence": [valid_evidence, {**valid_evidence, "revision": "head"}],
    }
    for invalid in (
        {},
        {**finding, "certainty": "certain"},
        {**finding, "confidence": 2},
        {**finding, "evidence": [valid_evidence, valid_evidence]},
        {**finding, "evidence": [{**valid_evidence, "end_line": 1}, finding["evidence"][1]]},
        {
            **finding,
            "evidence": [
                {**valid_evidence, "evidence_kind": "history"},
                finding["evidence"][1],
            ],
        },
    ):
        corrupt = json.dumps({**json.loads(payload), "findings": [invalid]})
        with pytest.raises(HistoryError, match="Invalid history report envelope"):
            store.save_report(report_id, corrupt, 10)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE reports SET payload=? WHERE report_id=?", (corrupt, report_id))
        with pytest.raises(HistoryError, match="Invalid history report envelope"):
            store.load_report(report_id, 9)
    with closing(sqlite3.connect(path)) as db, db:
        foreign = json.dumps({**json.loads(payload), "repository_id": "another-repository"})
        db.execute("UPDATE reports SET payload=? WHERE report_id=?", (foreign, report_id))
    with pytest.raises(HistoryError, match="belongs to a different repository"):
        store.load_report(report_id, 9)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE reports SET payload=? WHERE report_id=?", (payload, report_id))
    assert store.load_report(report_id, 10) is None
    with pytest.raises(HistoryError, match="Invalid history report envelope"):
        store.save_report(
            report_id,
            json.dumps(
                {
                    "schema_version": "1.0",
                    "report_id": report_id,
                }
            ),
            10,
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.save_report(report_id, payload, 11)
    with pytest.raises(HistoryError, match="outside"):
        HistoryIndex(repo / "inside.sqlite", reader)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=99")
    before = path.read_bytes()
    with pytest.raises(HistoryError, match="Unsupported"):
        store.load_report(report_id, 9)
    with pytest.raises(HistoryError, match="Unsupported"):
        store.refresh("main")
    assert path.read_bytes() == before


def test_failed_refresh_keeps_previous_checkpoint(repository, tmp_path, monkeypatch):
    repo, _, head = repository
    reader = GitReader(repo)
    store = HistoryIndex(tmp_path / "index.sqlite", reader)
    store.refresh("main")
    original = store.changes("main", expected_tip=head)
    (repo / "advance.txt").write_text("advance\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "advance")

    def unavailable(*args):
        raise HistoryError("Fixture diff failure")

    with monkeypatch.context() as patch:
        patch.setattr(reader, "diff", unavailable)
        with pytest.raises(HistoryError, match="Fixture diff failure"):
            store.refresh("main")
    assert store.changes("main", expected_tip=head) == original
    assert store.refresh("main")[1:] == (1, True)
    with pytest.raises(HistoryError, match="checkpoint changed"):
        store.changes("main", expected_tip=head)


def test_linked_worktree_rejects_index_in_common_git_dir(repository, tmp_path):
    repo, _, head = repository
    worktree = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(worktree), head)
    reader = GitReader(worktree)
    with pytest.raises(HistoryError, match="outside"):
        HistoryIndex(repo / ".git" / "index.sqlite", reader)


def test_deepening_unchanged_tip_matches_cold_index(repository, tmp_path):
    repo, _, head = repository
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--no-local", "--depth=1", str(repo), str(shallow))
    reader = GitReader(shallow)
    store = HistoryIndex(tmp_path / "index.sqlite", reader)
    assert store.refresh("main") == (head, 1, False)
    assert store.changes("main") == []
    git(shallow, "fetch", "--unshallow")
    assert store.refresh("main") == (head, 2, True)
    fresh = HistoryIndex(tmp_path / "fresh.sqlite", reader)
    assert fresh.refresh("main") == (head, 2, True)
    assert store.changes("main") == fresh.changes("main")


def test_history_cli(repository, tmp_path):
    repo, base, head = repository
    runner = CliRunner()
    index = tmp_path / "index.sqlite"
    before = snapshot(repo)

    def invoke(*args):
        return runner.invoke(app, ["history", *args, "--repo", str(repo), "--format", "json"])

    comparison = invoke("compare", "HEAD", "--base", "base", "--index", str(index))
    assert comparison.exit_code == 0, comparison.output
    payload = json.loads(comparison.stdout)
    assert (payload["base_tip_sha"], payload["merge_base_sha"], payload["head_sha"]) == (
        base,
        base,
        head,
    )
    assert payload["coverage"] == "partial"
    assert payload["findings"] == []
    store = HistoryIndex(index, GitReader(repo))
    assert json.loads(store.load_report(payload["report_id"], 0)) == payload
    commit = invoke("commit", "HEAD", "--blame", "new.txt")
    assert commit.exit_code == 0
    assert json.loads(commit.stdout)["blame"][0]["sha"] == base
    partial = invoke("commit", "HEAD", "--blame", "absent.txt")
    assert partial.exit_code == 0
    assert json.loads(partial.stdout)["diagnostics"][0]["rule_id"] == "blame_unavailable"
    cold = invoke("query", "--path", "old.txt")
    warm = invoke("query", "--path", "old.txt", "--index", str(index))
    assert cold.exit_code == warm.exit_code == 0
    assert json.loads(cold.stdout) == json.loads(warm.stdout)
    assert json.loads(cold.stdout)["change_frequency"] == {"old.txt": 2}
    symbols = invoke("query", "--symbol", "py://example:load")
    assert symbols.exit_code == 0, symbols.output
    assert json.loads(symbols.stdout)["occurrences"] == []
    assert invoke("query", "--since", "2020-01-02", "--until", "2020-01-01").exit_code == 2
    assert invoke("compare", "missing").exit_code == 1
    assert invoke("commit", "HEAD", "--parents", "bad").exit_code == 2
    assert snapshot(repo) == before
