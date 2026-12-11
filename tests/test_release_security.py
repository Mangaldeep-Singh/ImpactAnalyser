"""Release regressions for benign hostile-input fixtures and read-only boundaries."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app
from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.snapshot import read_snapshot
from impactanalyser.languages.registry import MAX_SOURCE_BYTES


def _checkout_bytes(repo: Path) -> dict[str, tuple[str, int]]:
    return {
        path.relative_to(repo).as_posix(): (
            hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns,
        )
        for path in repo.rglob("*") if path.is_file()
    }


def test_release_surfaces_keep_checkout_bytes_and_metadata_unchanged(
    repository, tmp_path, monkeypatch,
):
    repo, _, _ = repository
    (repo / "schema.sql").write_text("CREATE TABLE public.customer (id int, email text);")
    (repo / "app.py").write_text(
        'def load(cur): cur.execute("SELECT email FROM public.customer")'
    )
    (repo / ".gitattributes").write_text("*.sql filter=audit diff=audit\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Baseline")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "schema.sql").write_text("CREATE TABLE public.customer (id int);")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Drop column")

    marker = tmp_path / "helper-executed"
    helper = repo / "tripwire.sh"
    for script in (helper, repo / "post-checkout", repo / "post-index-change"):
        script.write_text(f'#!/bin/sh\n: > "{marker.as_posix()}"\n', encoding="utf-8")
        script.chmod(0o755)
    shell = f'sh "{helper.as_posix()}"'
    for key, command in (
        ("core.fsmonitor", shell), ("core.hooksPath", str(repo)),
        ("filter.audit.smudge", shell), ("filter.audit.clean", shell),
        ("diff.audit.textconv", shell), ("diff.external", shell),
    ):
        git(repo, "config", key, command)
    before = _checkout_bytes(repo)
    service = ReportService(tmp_path / "reports", tmp_path)
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(service.store_dir))
    client = TestClient(create_app(service))
    body = {"repo_path": str(repo), "base": base}
    runner = CliRunner()
    cli = runner.invoke(app, [
        "history", "compare", "HEAD", "--base", base, "--repo", str(repo), "--format", "json",
    ])
    assert cli.exit_code == 0, cli.output
    compared = client.post("/v1/compare", json=body)
    assert compared.status_code == 201
    report = compared.json()["report"]
    namespace = f"/api/v1/reports/{report['report_id']}"
    assert client.post("/v1/compare", json={**body, "working_tree": True}).status_code == 201
    context = client.get(f"{namespace}/evidence-diff", params={"path": "schema.sql"})
    assert context.status_code == 200
    assert client.get(f"{namespace}/export", params={"format": "html"}).status_code == 200
    for path in ("../schema.sql", ".git/config", str(repo / "schema.sql")):
        denied = client.get(f"{namespace}/evidence-diff", params={"path": path})
        assert denied.status_code == 400 and str(repo) not in denied.text
    for output in (repo / "new.html", repo / ".git" / "new.html"):
        result = runner.invoke(app, [
            "export", report["report_id"], "--format", "html", "--output", str(output),
        ])
        assert result.exit_code == 1 and "Traceback" not in result.output
        assert str(repo) not in result.output
    sarif = runner.invoke(app, [
        "ci", "sarif", report["report_id"], "--output", str(repo / "result.sarif"),
    ])
    assert sarif.exit_code == 2 and str(repo) not in sarif.output
    assert not marker.exists()
    assert _checkout_bytes(repo) == before


def test_release_rejections_disclose_no_checkout_or_database_details(
    repository, tmp_path, monkeypatch,
):
    repo, _, _ = repository
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    store = tmp_path / "store"
    store.mkdir()
    broken = store / "private-archive.sqlite"
    with closing(sqlite3.connect(broken)) as db:
        db.execute("PRAGMA user_version=999")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(allowed))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
    client = TestClient(create_app(ReportService(store, allowed)))
    denied = client.post("/v1/compare", json={"repo_path": str(repo)})
    assert denied.status_code == 400
    failure = client.get("/v1/reports")
    assert failure.status_code == 503
    assert failure.json() == {"detail": "Report store unavailable"}
    for response in (denied, failure):
        assert str(tmp_path) not in response.text and "Traceback" not in response.text
    runner = CliRunner()
    cli = runner.invoke(app, [
        "scan-python", str(repo / "old.txt"), "--root", str(allowed),
    ])
    assert cli.exit_code == 1 and "Traceback" not in cli.output
    cli = runner.invoke(app, ["history", "query", "--repo", str(repo), "--index", str(broken)])
    assert cli.exit_code == 1 and str(broken) not in cli.output and "Traceback" not in cli.output
    testing = pytest.importorskip("streamlit.testing.v1")
    dashboard = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"
    ui = testing.AppTest.from_file(str(dashboard), default_timeout=45).run()
    next(field for field in ui.text_input if field.label == "Local repository path").set_value(
        str(repo)
    ).run()
    assert not ui.exception
    assert any("outside the allowed scope" in error.value for error in ui.error)
    assert all(str(tmp_path) not in error.value for error in ui.error)


def test_committed_and_working_tree_isolate_invalid_source_families(repository):
    repo, _, _ = repository
    malformed = {
        "python.py": "def invalid(",
        "typescript.ts": "function !!!",
        "javascript.js": "function !!!",
        "Invalid.java": "public class {",
        "postgres.sql": "CREATE TABLE public.accounts (",
        "mysql/mysql.sql": "CREATE TABLE billing.accounts (id INT AUTO_INCREMENT",
        "tsql/tsql.sql": "CREATE TABLE [dbo].[Accounts] (id INT IDENTITY(",
        "oracle.pks": "CREATE OR REPLACE PACKAGE invalid AS PROCEDURE",
        "openapi.yaml": "openapi: 3.0.3\npaths: [",
        "notebook.ipynb": "{",
    }
    for name, source in malformed.items():
        path = repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(source, encoding="utf-8")
    suffixes = ("py", "ts", "js", "java", "sql", "pks", "yaml", "ipynb")
    for suffix in suffixes:
        (repo / f"binary.{suffix}").write_bytes(b"binary\0data")
        (repo / f"encoded.{suffix}").write_bytes(b"\xff\xfe")
        (repo / f"oversized.{suffix}").write_bytes(b"x" * (MAX_SOURCE_BYTES + 1))
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Hostile source fixtures")
    reader = GitReader(repo)
    snapshot = read_snapshot(reader, reader.resolve("HEAD"))
    assert len(snapshot.parse_failures) == 1
    assert snapshot.parse_failures[0].path == "notebook.ipynb"
    for preview in (False, True):
        report = compare_repository(
            reader, "HEAD^", None if preview else "HEAD", working_tree=preview,
        )
        assert report.coverage == "partial"
        files = {diagnostic.file for diagnostic in report.diagnostics}
        assert set(malformed) <= files
        assert all(f"{prefix}.{suffix}" in files
                   for prefix in ("binary", "encoded", "oversized") for suffix in suffixes)


def test_release_exports_reject_nested_checkouts_and_separate_git_metadata(
    tmp_path, monkeypatch,
):
    repo = tmp_path / "work"
    repo.mkdir()
    metadata = tmp_path / "separate-git"
    git(repo, "init", "-b", "main", "--separate-git-dir", str(metadata))
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "source.py").write_text("def method(): return 1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Original checkout")
    nested = repo / "nested"
    nested.mkdir()
    git(nested, "init", "-b", "main")
    archive = tmp_path / "archive"
    service = ReportService(archive, tmp_path)
    client = TestClient(create_app(service))
    compared = client.post("/v1/compare", json={"repo_path": str(repo)})
    assert compared.status_code == 201, compared.text
    report = compared.json()["report"]
    original = tmp_path / "original.json"
    stored = client.get(f"/reports/{report['report_id']}")
    assert stored.status_code == 200
    original.write_text(stored.text, encoding="utf-8")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    runner = CliRunner()
    for value, store in (
        (report["report_id"], archive), (str(original), tmp_path / "missing"),
    ):
        monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
        for location in (nested, metadata / "objects"):
            html, sarif = location / "unwanted.html", location / "unwanted.sarif"
            assert runner.invoke(app, [
                "export", value, "--format", "html", "--output", str(html),
            ]).exit_code == 1
            assert runner.invoke(app, [
                "ci", "sarif", value, "--output", str(sarif),
            ]).exit_code == 2
            assert not html.exists() and not sarif.exists()
