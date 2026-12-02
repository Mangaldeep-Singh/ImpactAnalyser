import json
import sqlite3
from contextlib import closing

import pytest
from conftest import git
from test_git_history import snapshot
from typer.testing import CliRunner

from impactanalyser.cli.main import app
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex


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
    payload = '{"schema_version":"1.0","report_id":"example"}'
    store.save_report("example", payload, 10)
    assert store.load_report("example", 9) == payload
    assert store.load_report("example", 10) is None
    with pytest.raises(sqlite3.IntegrityError):
        store.save_report("example", payload, 11)
    with pytest.raises(HistoryError, match="outside"):
        HistoryIndex(repo / "inside.sqlite", reader)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=99")
    before = path.read_bytes()
    with pytest.raises(HistoryError, match="Unsupported"):
        store.load_report("example", 9)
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
    cold = invoke("query", "--path", "old.txt")
    warm = invoke("query", "--path", "old.txt", "--index", str(index))
    assert cold.exit_code == warm.exit_code == 0
    assert json.loads(cold.stdout) == json.loads(warm.stdout)
    assert json.loads(cold.stdout)["change_frequency"] == {"old.txt": 2}
    assert invoke("query", "--symbol", "py://example:load").exit_code == 1
    assert invoke("query", "--since", "2020-01-02", "--until", "2020-01-01").exit_code == 2
    assert invoke("compare", "missing").exit_code == 1
    assert invoke("commit", "HEAD", "--parents", "bad").exit_code == 2
    assert snapshot(repo) == before
