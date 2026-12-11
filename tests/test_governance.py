import json
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app


@pytest.fixture
def changed_repository(repository):
    repo, _, _ = repository
    (repo / "baseline.py").write_text("def invalid(")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "baseline diagnostic")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "new.py").write_text("def unknown(")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "changed diagnostic")
    return repo, base


def test_signoffs_apply_only_to_the_current_report_and_revision(
    changed_repository, tmp_path, monkeypatch,
):
    repo, base = changed_repository
    store = tmp_path / "reports"
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
    client = TestClient(create_app(ReportService(store, tmp_path)))
    body = {"repo_path": str(repo), "base": base, "include_verification": True}
    compared = client.post("/v1/compare", json=body)
    assert compared.status_code == 201, compared.text
    detail = compared.json()
    report_id = detail["report"]["report_id"]
    url = f"/api/v1/reports/{report_id}/signoffs"
    ledger = client.get(url).json()
    gates = ledger["gates"]
    assert ledger["current"] and len(gates) == 1 and gates[0]["status"] == "pending"
    assert any(item["diagnostic"] and item["diagnostic"]["file"] == "baseline.py"
               for item in detail["gates"]["baseline"])
    review = {
        "gate_id": gates[0]["gate_id"], "reviewer": "schema-owner",
        "decision": "approved", "rationale": "Examined the changed file", "ticket_ref": "DEV-42",
    }
    assert client.post(url, json={**review, "rationale": " "}).status_code == 422
    assert client.post(url, json={**review, "gate_id": "/diagnostics/999"}).status_code == 400
    assert client.post(url, json={**review, "decision": "rejected"}).status_code == 201
    detail_url = f"/v1/reports/{report_id}"
    assert client.get(detail_url).json()["verification"]["status"] == "failed"
    signed = client.post(url, json=review)
    assert signed.status_code == 201, signed.text
    assert [item["decision"] for item in signed.json()["audit"]] == ["rejected", "approved"]
    assert signed.json()["audit"][-1]["head_sha"] == git(repo, "rev-parse", "HEAD")
    assert client.get(detail_url).json()["verification"]["status"] == "ready"

    report_path, plan_path = tmp_path / "report.json", tmp_path / "plan.json"
    report_path.write_text(json.dumps(detail["report"]))
    plan_path.write_text(json.dumps(detail["migration_plan"]))
    cli = CliRunner().invoke(app, [
        "migration", "verify", str(report_path), str(plan_path), "--format", "json",
    ])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["status"] == "ready"
    listed = CliRunner().invoke(app, ["gates", "list", report_id])
    assert json.loads(listed.output) == signed.json()

    git(repo, "commit", "--allow-empty", "-m", "new head")
    assert client.get(url).json()["gates"][0]["status"] == "stale"
    assert client.get(detail_url).json()["verification"]["status"] == "manual_review"
    assert client.post(url, json=review).status_code == 400
    new_id = client.post("/v1/compare", json=body).json()["report"]["report_id"]
    fresh = client.get(f"/api/v1/reports/{new_id}/signoffs").json()
    assert fresh["gates"][0]["status"] == "pending" and fresh["audit"] == []
    preview_id = client.post("/v1/compare", json={
        **body, "working_tree": True,
    }).json()["report"]["report_id"]
    assert client.post(f"/api/v1/reports/{preview_id}/signoffs", json=review).status_code == 400


def test_dashboard_can_record_a_review(changed_repository, tmp_path, monkeypatch):
    repo, base = changed_repository
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path / "reports"))
    entry = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"
    ui = testing.AppTest.from_file(str(entry), default_timeout=45).run()
    for label, value in (("Local repository path", str(repo)), ("Base branch or ref", base)):
        next(field for field in ui.text_input if field.label == label).set_value(value)
    ui.run()
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    next(field for field in ui.text_input if field.label == "Reviewer").set_value("Reviewer")
    next(field for field in ui.text_area if field.label == "Rationale").set_value("Reviewed")
    next(button for button in ui.button if button.label == "Record sign-off").click().run()
    assert not ui.exception and not ui.error
    assert ui.session_state["active_report"].verification.status == "ready"
    assert any("1 approved" in item.value for item in ui.markdown)
    git(repo, "commit", "--allow-empty", "-m", "new head after approval")
    ui.run()
    assert not ui.exception and not ui.error
    assert next(value.value for value in ui.metric if value.label == "Verification") == (
        "manual review"
    )
    assert any("1 stale" in item.value for item in ui.markdown)


def test_signed_scope_exclusions_do_not_pass_structural_preflight(changed_repository, tmp_path):
    repo, base = changed_repository
    service = ReportService(tmp_path / "reports", tmp_path)
    compared = TestClient(create_app(service)).post("/v1/compare", json={
        "repo_path": str(repo), "base": base, "languages": ["typescript"],
        "include_verification": True,
    })
    assert compared.status_code == 201, compared.text
    from uuid import UUID

    from impactanalyser.governance import SignoffRequest

    identity = UUID(compared.json()["report"]["report_id"])
    ledger = service.signoffs(identity)
    assert ledger is not None and ledger.gates
    for row in ledger.gates:
        service.record_signoff(identity, SignoffRequest(
            gate_id=row.gate_id, reviewer="reviewer", decision="approved", rationale="Reviewed",
        ))
    detail = service.get(identity)
    assert detail is not None and detail.verification is not None
    assert detail.verification.status == "manual_review"
    assert any(check.name == "preflight.analysis_scope" for check in detail.verification.checks)
