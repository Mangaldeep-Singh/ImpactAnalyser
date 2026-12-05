import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app


def test_compare_persistence_graph_and_cli_parity(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    schema = repo / "schema.sql"
    schema.write_text("CREATE TABLE public.customer (id integer, email text);", encoding="utf-8")
    (repo / "consumer.py").write_text(
        'def load(cur):\n    cur.execute("SELECT email FROM public.customer")\n',
        encoding="utf-8",
    )
    (repo / "unrelated.py").write_text("def broken(", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "schema and consumer")
    git(repo, "tag", "schema-base")
    schema.write_text("CREATE TABLE public.customer (id integer);", encoding="utf-8")
    (repo / "new.py").write_text("def broken(", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "remove customer email")
    before = git(repo, "status", "--short")
    service = ReportService(tmp_path / "reports", tmp_path)
    client = TestClient(create_app(service))
    assert client.get("/v1/health").json()["report_schema_version"] == "1.0"
    schema = client.get("/openapi.json").json()["components"]["schemas"]["ReportDetail"]
    assert schema["properties"]["report"]["$ref"].endswith("/CompareReport")
    request = {
        "repo_path": str(repo),
        "base": "schema-base",
        "head": "HEAD",
        "include_synthesis": True,
        "include_plan": True,
        "include_verification": True,
    }
    response = client.post("/v1/compare", json=request)
    assert response.status_code == 201, response.text
    detail = response.json()
    report = detail["report"]
    report_id = report["report_id"]
    assert client.get(f"/reports/{report_id}").json() == report
    with monkeypatch.context() as patch:

        def fail_regeneration(*args):
            pytest.fail("Stored enrichment must survive changes to the planner")

        patch.setattr(ReportService, "_detail", fail_regeneration)
        assert client.get(f"/v1/reports/{report_id}").json() == detail
    assert [r["report_id"] for r in client.get("/v1/reports").json()] == [report_id]
    assert detail["synthesis"]["report_id"] == report_id
    assert detail["migration_plan"]["strategy"] == "phased"
    assert detail["verification"]["status"] == "manual_review"
    graph = client.get(f"/v1/reports/{report_id}/blast-radius").json()
    assert graph == report["graph"]
    finding = report["findings"][0]
    assert {node["id"] for node in graph["nodes"]} == {finding["target_id"], finding["consumer_id"]}
    assert graph["paths"][0]["edge_ids"] == [graph["edges"][0]["id"]]
    assert graph["paths"][0]["certainty"] == finding["certainty"] == "confirmed"
    assert graph["edges"][0]["source_id"] == finding["consumer_id"]
    assert client.get(f"/v1/reports/{report_id}/gates").json() == detail["gates"]
    assert {item["diagnostic"]["file"] for item in detail["gates"]["in_scope"]} == {"new.py"}
    baseline = [item["diagnostic"] for item in detail["gates"]["baseline"] if item["diagnostic"]]
    assert {d["file"] for d in baseline} == {"unrelated.py"}

    cli = CliRunner().invoke(
        app,
        [
            "history",
            "compare",
            "HEAD",
            "--base",
            "schema-base",
            "--repo",
            str(repo),
            "--format",
            "json",
            "--index",
            str(tmp_path / "cli.sqlite"),
        ],
    )
    assert cli.exit_code == 0, cli.output
    cli_report = json.loads(cli.stdout)
    cli_service = ReportService(tmp_path / "reports", tmp_path, report_db=tmp_path / "cli.sqlite")
    cli_client = TestClient(create_app(cli_service))
    assert cli_client.get(f"/reports/{cli_report['report_id']}").json() == cli_report
    volatile = {"report_id", "created_at"}
    assert {k: v for k, v in cli_report.items() if k not in volatile} == {
        k: v for k, v in report.items() if k not in volatile
    }
    assert git(repo, "status", "--short") == before
    report["graph"]["paths"][0]["edge_ids"] = ["missing-hop"]
    with closing(sqlite3.connect(next(service.store_dir.glob("*.sqlite")))) as db, db:
        db.execute(
            "UPDATE reports SET payload=? WHERE report_id=?", (json.dumps(report), report_id)
        )
    assert client.get(f"/reports/{report_id}").status_code == 503


def test_http_error_and_expiry_contract(repository, tmp_path):
    repo, _, _ = repository
    service = ReportService(tmp_path / "reports", tmp_path)
    client = TestClient(create_app(service))
    id_value = str(UUID(int=1))
    unavailable = client.get(f"/reports/{id_value}")
    assert unavailable.status_code == 503
    assert unavailable.json() == {"detail": "Report store unavailable"}
    assert client.get("/reports/not-a-uuid").json() == {"detail": "Invalid report ID"}
    assert client.get("/reports/not-a-uuid").status_code == 422
    assert client.post("/v1/compare", json={"repo_path": 42}).status_code == 422
    for request in (
        {"repo_path": "missing"},
        {"repo_path": str(tmp_path)},
        {"repo_path": "../repo"},
        {"repo_path": str(repo), "base": "missing"},
    ):
        response = client.post("/v1/compare", json=request)
        assert response.status_code == 400
        assert "Traceback" not in response.text
    detail = client.post("/v1/compare", json={"repo_path": str(repo), "base": "base"}).json()
    report_id = detail["report"]["report_id"]
    missing = client.get(f"/reports/{id_value}")
    assert missing.status_code == 404 and missing.json() == {"detail": "Report not found"}
    path = next(service.store_dir.glob("*.sqlite"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE reports SET expires_at=0")
    assert client.get(f"/reports/{report_id}").status_code == 404
    assert client.get("/v1/reports").json() == []


def test_legacy_one_table_store_returns_original_payload(tmp_path):
    path = tmp_path / "legacy.sqlite"
    report_id = str(UUID(int=1))
    now = datetime.now(UTC)
    payload = json.dumps(
        {
            "schema_version": "1.0",
            "report_id": report_id,
            "repository_id": "approved-example",
            "requested_base": "main",
            "requested_head": "HEAD",
            "base_tip_sha": "a" * 40,
            "merge_base_sha": "a" * 40,
            "head_sha": "b" * 40,
            "branch": "feature",
            "comparison_policy": "unique_merge_base",
            "created_at": now.isoformat(),
            "coverage": "complete",
            "findings": [
                {
                    "rule_id": "PG_REMOVED_COLUMN_READ",
                    "target_id": "pg://public/t/column/email",
                    "consumer_id": "py://app:read",
                    "certainty": "confirmed",
                    "confidence": 1,
                    "evidence": [
                        {
                            "revision": side,
                            "file": "app.py",
                            "line": 1,
                            "snippet": "SELECT email FROM public.t",
                            "rule_id": "fixture",
                        }
                        for side in ("base", "head")
                    ],
                }
            ],
            "diagnostics": [],
        },
        indent=2,
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE reports(report_id TEXT PRIMARY KEY, expires_at INT, payload TEXT)")
        db.execute("PRAGMA user_version=1")
        db.execute(
            "INSERT INTO reports VALUES(?,?,?)",
            (report_id, int((now + timedelta(days=30)).timestamp()), payload),
        )
    client = TestClient(create_app(ReportService(tmp_path / "new", tmp_path, report_db=path)))
    assert client.get(f"/reports/{report_id}").text == payload
    assert client.get(f"/v1/reports/{report_id}").json()["report"] == json.loads(payload)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version=2")
    response = client.get(f"/reports/{report_id}")
    assert response.status_code == 503
    assert response.json() == {"detail": "Report store unavailable"}
