from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService

DASHBOARD = Path(__file__).parents[1] / "src" / "impactanalyser" / "ui" / "dashboard.py"


@pytest.fixture
def ml_repository(repository):
    repo, _, _ = repository
    source = 'def choose(df):\n    return df[["risk_tier", "exposure"]]\n'
    fixtures = {
        "training.py": source,
        "serving.py": source,
        "pipeline.yaml": (
            "model_name: risk_score\nfeatures: [risk_tier, exposure]\n"
            "training_script: training.py\nserving_script: serving.py\n"
        ),
        "notebook.ipynb": '{"cells": [], "nbformat": 4, "nbformat_minor": 4}',
        "client.ts": "export const ready = true;\n",
        "extra.js": "function check() { return true; }\n",
        "Risk.java": "class Risk {}\n",
        "mysql.sql": "CREATE TABLE `billing`.`scores` (id INT AUTO_INCREMENT PRIMARY KEY);\n",
        "tsql.sql": "CREATE TABLE [dbo].[scores] (id INT IDENTITY PRIMARY KEY);\nGO\n",
        "retired.sql": "CREATE TABLE billing.retired (id int);\n",
    }
    for name, text in fixtures.items():
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add ML fixture")
    git(repo, "tag", "ml-base")
    (repo / "training.py").write_text(source.replace('"risk_tier", ', ""), encoding="utf-8")
    git(repo, "rm", "retired.sql")
    git(repo, "add", "training.py")
    git(repo, "commit", "-m", "change training features")
    return repo


def test_profile_route_reports_families_and_rejects_invalid_inputs(ml_repository, tmp_path):
    service = ReportService(tmp_path / "reports", tmp_path)
    client = TestClient(create_app(service))
    endpoint = "/api/v1/repos/profile"
    body = {"repo_path": str(ml_repository)}
    result = client.post(endpoint, json=body)
    assert result.status_code == 200, result.text
    profile = result.json()
    assert profile["commit_sha"] == git(ml_repository, "rev-parse", "HEAD")
    assert {row["key"]: row["file_count"] for row in profile["supported_languages"]} == {
        "python": 2, "notebook": 1, "ml_config": 1, "typescript": 1,
        "javascript": 1, "java": 1, "mysql": 1, "tsql": 1,
    }
    assert not profile["unsupported_languages"]
    before = client.post(endpoint, json={**body, "ref": "base"})
    assert before.status_code == 200
    assert not before.json()["supported_languages"]
    assert client.post(endpoint, json={**body, "ref": "unknown"}).status_code == 400
    assert client.post(endpoint, json={"repo_path": ".."}).status_code == 400
    assert client.post(endpoint, json={**body, "languages": []}).status_code == 422
    assert not service.store_dir.exists()


def test_dashboard_profiles_and_inspects_ml_skew(ml_repository, tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path / "reports"))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=45).run()
    next(field for field in ui.text_input if field.label == "Local repository path").set_value(
        str(ml_repository)
    )
    next(field for field in ui.text_input if field.label == "Base branch or ref").set_value(
        "ml-base"
    )
    ui.run()
    assert not ui.exception and not ui.error
    languages = next(field for field in ui.multiselect if field.label == "Languages to analyze")
    assert set(languages.options) == {
        "Python (2)", "Jupyter Notebook (1)", "ML Config (1)", "TypeScript (1)",
        "JavaScript (1)", "Java (1)", "MySQL (1)", "SQL Server T-SQL (1)",
    }
    assert set(languages.value) == {
        "python", "notebook", "ml_config", "typescript", "javascript", "java", "mysql", "tsql",
    }
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    assert not ui.exception and not ui.error
    assert not any(
        row.rule_id == "snapshot.language_scope"
        for row in ui.session_state["active_report"].report.diagnostics
    )
    for label in ("Graph consumer layer", "Consumer layer"):
        field = next(field for field in ui.selectbox if field.label == label)
        assert "ML / Notebooks" in field.options
    kind = next(field for field in ui.selectbox if field.label == "Finding kind")
    assert "Training-serving skew" in kind.options
    kind.select("ml_training_serving_skew").run()
    assert any("ml_training_serving_skew" in item.value for item in ui.text)
    language = next(field for field in ui.selectbox if field.label == "Graph consumer language")
    assert "Python" in language.options
    language.select("python").run()
    assert ui.get("vega_lite_chart") or ui.get("arrow_vega_lite_chart")
    languages = next(field for field in ui.multiselect if field.label == "Languages to analyze")
    languages.set_value(["python"]).run()
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    assert not ui.exception and not ui.error
    scoped = ui.session_state["active_report"].report
    assert scoped.coverage == "partial"
    assert any(row.rule_id == "snapshot.language_scope" for row in scoped.diagnostics)
    next(field for field in ui.text_input if field.label == "Target branch or ref").set_value(
        "missing-ref"
    ).run()
    assert not ui.exception
    assert ui.error and not ui.metric and not ui.multiselect
