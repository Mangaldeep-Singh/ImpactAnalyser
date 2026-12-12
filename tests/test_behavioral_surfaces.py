"""Exercise callable and DML findings in the API, archive, and dashboard."""

import json
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app

DASHBOARD = Path(__file__).parents[1] / "src" / "impactanalyser" / "ui" / "dashboard.py"


@pytest.fixture
def behavioral_repo(repository):
    repo, _, _ = repository
    calls = (
        "import lib\n"
        "def read(cur):\n    return cur.execute('SELECT status_code FROM billing.invoices')\n"
        "def entry(cur):\n    return read(cur), lib.changed(), lib.removed(), lib.bind(1)\n"
    )
    (repo / "app.py").write_text(calls, encoding="utf-8")
    (repo / "lib.py").write_text(
        "def changed(): return 1\ndef removed(): pass\ndef bind(value): return value\n",
        encoding="utf-8",
    )
    (repo / "invoices.sql").write_text(
        "CREATE TABLE billing.invoices (id int, status_code text);", encoding="utf-8"
    )
    (repo / "procedures.pls").write_text(
        "CREATE PROCEDURE HR.RECORD_ITEM IS BEGIN NULL; END;\n/\n"
        "CREATE PROCEDURE HR.ENTRY IS BEGIN HR.RECORD_ITEM(); END;\n/\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "behavioral base")
    git(repo, "tag", "behavioral-base")
    (repo / "lib.py").write_text(
        "def changed(): return 2\ndef bind(value, *, extra): return value\n",
        encoding="utf-8",
    )
    (repo / "archive.py").write_text(
        "def archive_invoice(cur):\n"
        "    cur.execute(\"UPDATE billing.invoices SET status_code = 'ARCHIVED'\")\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "alter callable and add archive writer")
    return repo


def test_callers_api_and_cli_parity(behavioral_repo, tmp_path):
    repo = behavioral_repo
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    for symbol, caller in [
        ("changed", "py://app:entry"),
        ("HR.RECORD_ITEM", "oracle://HR/ENTRY/procedure"),
    ]:
        response = client.post("/v1/callers", json={"repo_path": str(repo), "symbol": symbol})
        assert response.status_code == 200, response.text
        result = response.json()
        assert [row["caller_canonical_id"] for row in result["callers"]] == [caller]
        assert result["direct_calls"][0]["evidence"][0]["line"] >= 1
        cli = CliRunner().invoke(app, ["callers", symbol, "--repo", str(repo), "--format", "json"])
        assert cli.exit_code == 0, cli.output
        assert json.loads(cli.output) == result
    assert (
        client.post("/v1/callers", json={"repo_path": str(repo), "symbol": "absent"}).status_code
        == 400
    )
    assert (
        client.post("/v1/callers", json={"repo_path": "../repo", "symbol": "changed"}).status_code
        == 400
    )
    assert (
        client.post("/v1/callers", json={"repo_path": str(repo), "symbol": 42}).status_code == 422
    )
    assert not git(repo, "status", "--short")


def test_behavioral_report_archive_synthesis_and_dashboard(behavioral_repo, tmp_path, monkeypatch):
    repo = behavioral_repo
    store = tmp_path / "reports"
    service = ReportService(store, tmp_path)
    client = TestClient(create_app(service))
    response = client.post(
        "/v1/compare",
        json={
            "repo_path": str(repo),
            "base": "behavioral-base",
            "include_synthesis": True,
            "include_plan": True,
            "include_verification": True,
        },
    )
    assert response.status_code == 201, response.text
    detail = response.json()
    report = detail["report"]
    assert report["schema_version"] == "1.0"
    assert {item["finding_kind"] for item in report["findings"]} == {
        "behavioral_body_change",
        "behavioral_write_to_read",
        "python_signature_break",
        "call_graph",
    }
    report_id = report["report_id"]
    assert client.get(f"/v1/reports/{report_id}").json() == detail
    assert client.get(f"/v1/reports/{report_id}/blast-radius").json() == report["graph"]
    write_indexes = {
        index
        for index, finding in enumerate(report["findings"])
        if finding["finding_kind"] == "behavioral_write_to_read"
    }
    for index in write_indexes:
        assert report["findings"][index]["writer"]["operation"] == "UPDATE"
        assert report["findings"][index]["certainty"] == "inferred"
        assert any(
            gate["gate"]["evidence_id"] == f"/findings/{index}"
            for gate in detail["gates"]["in_scope"]
        )
    claims = [
        claim
        for specialist in detail["synthesis"]["specialists"]
        for claim in specialist["claims"]
        if claim["finding_id"] in {f"/findings/{index}" for index in write_indexes}
    ]
    assert claims and all(claim["certainty"] == "inferred" for claim in claims)
    assert detail["verification"]["status"] == "manual_review"

    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=30)
    ui.run()
    ui.radio[0].set_value("Load report").run()
    next(field for field in ui.text_input if field.label == "Or enter report ID").set_value(
        report_id
    )
    next(button for button in ui.button if button.label == "Load report").click().run()
    assert not ui.exception
    finding_kind = next(field for field in ui.selectbox if field.label == "Finding kind")
    assert set(finding_kind.options) >= {
        "Callable body review",
        "Data write to reader",
        "Python signature compatibility",
        "Callable dependency",
    }
    finding_kind.select("behavioral_write_to_read").run()
    assert not ui.exception
    assert any(item.label == "Writer evidence · UPDATE" for item in ui.expander)
    ui.radio[0].set_value("Look up callers").run()
    next(field for field in ui.text_input if field.label == "Local repository path").set_value(
        str(repo)
    ).run()
    next(
        field for field in ui.text_input if field.label == "Callable name or canonical ID"
    ).set_value("changed")
    next(button for button in ui.button if button.label == "Look up callers").click().run()
    assert not ui.exception
    assert any(
        option.startswith("py://app:entry")
        for field in ui.selectbox
        if field.label == "Inspect a caller path"
        for option in field.options
    )
    assert not git(repo, "status", "--short")
