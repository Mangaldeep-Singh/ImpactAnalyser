import json
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app


def test_export_and_context_across_archive_api_and_cli(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    (repo / "query.py").write_text(
        'def read(cur):\n    cur.execute("SELECT email FROM public.accounts")\n'
    )
    table = repo / "schema.sql"
    table.write_text("CREATE TABLE public.accounts (id int, email text);\n")
    (repo / "baseline.txt").write_text("untouched")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "report base")
    base = git(repo, "rev-parse", "HEAD")
    table.write_text("CREATE TABLE public.accounts (id int);\n")
    (repo / "review.py").write_text("def invalid(")
    (repo / "binary.bin").write_bytes(b"binary\0")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "remove email field")
    store = tmp_path / "reports"
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    client = TestClient(create_app(ReportService(store, tmp_path)))
    response = client.post("/v1/compare", json={"repo_path": str(repo), "base": base})
    assert response.status_code == 201, response.text
    detail = response.json()
    report = detail["report"]
    api = f"/api/v1/reports/{report['report_id']}"
    span = client.get(f"{api}/evidence-diff", params={"path": "schema.sql", "line": 1})
    assert span.status_code == 200, span.text
    assert "-CREATE TABLE public.accounts (id int, email text);" in span.json()["diff"]
    assert "+CREATE TABLE public.accounts (id int);" in span.json()["diff"]
    untouched = client.get(f"{api}/evidence-diff", params={"path": "query.py", "line": 2}).json()
    assert untouched["head"]["lines"][1]["line"] == 2 and untouched["diff"] == ""
    for path in ("baseline.txt", "../schema.sql", ".git/config"):
        assert client.get(f"{api}/evidence-diff", params={"path": path}).status_code == 400
    binary = client.get(f"{api}/evidence-diff", params={"path": "binary.bin"}).json()
    assert binary["head"]["status"] == "unavailable" and binary["base"]["status"] == "missing"

    gate_id = detail["gates"]["in_scope"][0]["gate"]["evidence_id"]
    signed = client.post(f"{api}/signoffs", json={
        "gate_id": gate_id, "reviewer": "@owner",
        "decision": "approved", "rationale": "<script>alert(1)</script>",
    })
    assert signed.status_code == 201, signed.text
    html = client.get(f"{api}/export", params={"format": "html"})
    assert html.status_code == 200 and "attachment" in html.headers["content-disposition"]
    assert "<script>" not in html.text and "&lt;script&gt;" in html.text
    assert "query.py:2" in html.text and "Rollback trigger" in html.text
    md = client.get(f"{api}/export", params={"format": "markdown"})
    assert "## Grounded AI risk brief" in md.text and "&#64;owner" in md.text
    original = tmp_path / "report.json"
    original.write_text(json.dumps(report))
    output = tmp_path / "executive.md"
    result = CliRunner().invoke(app, [
        "export", str(original), "--format", "markdown", "--output", str(output),
    ])
    assert result.exit_code == 0, result.output
    assert output.read_text(encoding="utf-8") == md.text
    testing = pytest.importorskip("streamlit.testing.v1")
    dashboard = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"
    ui = testing.AppTest.from_file(str(dashboard), default_timeout=45).run()
    for label, value in (("Local repository path", str(repo)), ("Base branch or ref", base)):
        next(field for field in ui.text_input if field.label == label).set_value(value)
    ui.run()
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    next(field for field in ui.selectbox if field.label == "Evidence location").select(
        ("schema.sql", 1)
    )
    next(toggle for toggle in ui.toggle if toggle.label == "Load source context").set_value(
        True
    ).run()
    assert not ui.exception and not ui.error
    assert any("+CREATE TABLE public.accounts" in item.value for item in ui.code)
    assert {button.proto.label for button in ui.get("download_button")} == {
        "Download Markdown report", "Download HTML report",
    }
