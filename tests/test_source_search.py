from pathlib import Path

import pytest
from conftest import git
from starlette.testclient import TestClient

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.history import search


@pytest.fixture
def invoice_repo(repository):
    repo, _, _ = repository
    source = repo / "invoice.py"
    source.write_text(
        "def archive_invoice():\n    status = 'status archived'\n"
        "    status_code = status\n    # status\n",
        encoding="utf-8",
    )
    git(repo, "add", "invoice.py")
    git(repo, "commit", "-m", "add invoice")
    source.write_text("def archive_pending(): pass\n", encoding="utf-8")
    return repo


def test_search_modes_use_committed_source(invoice_repo, tmp_path):
    repo = invoice_repo
    before = git(repo, "status", "--short")
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))

    def search(mode, query):
        response = client.post(
            "/v1/source-search",
            json={
                "repo_path": str(repo),
                "mode": mode,
                "query": query,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()["matches"]

    assert [match["symbol"] for match in search("callable", "archive_*")] == [
        "py://invoice:archive_invoice",
    ]
    assert [match["line"] for match in search("identifier", "status")] == [2, 3]
    assert [match["line"] for match in search("text", "status archived")] == [2]
    assert [match["line"] for match in search("regex", r"^\s*status(?:_code)?\s*=")] == [2, 3]
    assert search("text", "archive_pending") == []
    response = client.post("/v1/source-search", json={
        "repo_path": str(repo), "mode": "regex", "query": "[",
    })
    assert response.status_code == 400
    assert response.json() == {"detail": "Enter a valid regular expression."}
    assert git(repo, "status", "--short") == before


def test_dashboard_wildcard_opens_exact_caller_report(invoice_repo, tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    dashboard = Path(__file__).parents[1] / "src" / "impactanalyser" / "ui" / "dashboard.py"
    ui = testing.AppTest.from_file(str(dashboard), default_timeout=30).run()
    ui.radio[0].set_value("Look up callers").run()
    ui.selectbox[0].set_value("Callable wildcard").run()
    ui.text_input(key="caller_repo").set_value(str(invoice_repo)).run()
    next(item for item in ui.text_input if item.label == "Search query").set_value("archive_*")
    next(item for item in ui.button if item.label == "Search committed source").click().run()
    assert not ui.exception
    match = next(field for field in ui.selectbox if field.label == "Matching callable")
    assert match.value == "py://invoice:archive_invoice"
    next(button for button in ui.button if button.label.startswith("Show callers")).click().run()
    assert not ui.exception
    assert any(heading.value == "Static callers" for heading in ui.subheader)


@pytest.mark.parametrize(
    ("mode", "query", "lines"),
    [("Python identifier", "status", [2, 3]), ("Regular expression", "^def archive_", [1])],
)
def test_dashboard_source_search(invoice_repo, tmp_path, monkeypatch, mode, query, lines):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    dashboard = Path(__file__).parents[1] / "src" / "impactanalyser" / "ui" / "dashboard.py"
    ui = testing.AppTest.from_file(str(dashboard), default_timeout=30).run()
    ui.radio[0].set_value("Look up callers").run()
    ui.selectbox[0].set_value(mode).run()
    ui.text_input(key="caller_repo").set_value(str(invoice_repo)).run()
    next(item for item in ui.text_input if item.label == "Search query").set_value(query)
    next(item for item in ui.button if item.label == "Search committed source").click().run()
    assert not ui.exception and not ui.error
    assert list(ui.dataframe[0].value["Line"]) == lines


def test_regex_budget_reports_clean_error(invoice_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(search, "_REGEX_SECONDS", 0)
    response = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path))).post(
        "/v1/source-search", json={"repo_path": str(invoice_repo), "mode": "regex", "query": "def"},
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "Regular expression search timed out. Narrow the pattern."}
