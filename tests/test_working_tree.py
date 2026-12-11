import json
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app
from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import CompareReport
from impactanalyser.history.working_tree import _windows_handle_in_checkout, local_source


@pytest.fixture
def dirty_repository(repository):
    repo, _, _ = repository
    clean = {
        ".gitignore": "private.py\n",
        "service.py": "def serve(x): return x\ndef caller(): return serve(1)\n",
        "db.sql": "CREATE TABLE public.inventory (old_code text, id int);",
        "report.sql": "SELECT old_code FROM public.inventory;",
        "Risk.java": "class Risk { int assess(int n){ return n; } int call(){ return assess(1); }}",
        "client.ts": "function read(x: number){return x;} export function use(){return read(1);}",
        "old.py": "def retired(): pass",
        "training.py": 'def choose(df):\n    return df[["risk_tier", "exposure"]]\n',
        "serving.py": 'def choose(df):\n    return df[["risk_tier", "exposure"]]\n',
        "ml.yaml": (
            "model_name: risk_score\nfeatures: [risk_tier, exposure]\n"
            "training_script: training.py\nserving_script: serving.py\n"
        ),
    }
    for name, source in clean.items():
        (repo / name).write_text(source, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "preview baseline")
    (repo / "service.py").write_text(clean["service.py"].replace("serve(x)", "serve(x, y)"))
    git(repo, "add", "service.py")
    (repo / "db.sql").write_text(clean["db.sql"].replace("old_code text, ", ""))
    java = clean["Risk.java"].replace("assess(int n)", "assess(int n,int x)")
    (repo / "Risk.java").write_text(java)
    (repo / "client.ts").write_text(clean["client.ts"].replace("x: number", "x: number, y: number"))
    (repo / "old.py").unlink()
    (repo / "private.py").write_text("def ignored(): pass")
    (repo / "pipeline.yaml").write_text("model_name: forecast\nfeatures: [old_code]\n")
    (repo / "training.py").write_text(clean["training.py"].replace('"risk_tier", ', ""))
    return repo


def test_preview_uses_disk_changes_without_touching_index_or_head(dirty_repository):
    repo = dirty_repository
    reader = GitReader(repo)
    index = repo / ".git" / "index"
    before = git(repo, "status", "--porcelain"), index.read_bytes(), git(repo, "rev-parse", "HEAD")
    report = compare_repository(reader, "HEAD", None, working_tree=True)
    assert report.head_sha is None and report.working_tree_digest
    assert CompareReport.model_validate_json(report.as_json()) == report
    assert {row.new_path or row.old_path: row.kind for row in report.files} == {
        "Risk.java": "M", "client.ts": "M", "db.sql": "M", "old.py": "D",
        "pipeline.yaml": "A", "service.py": "M", "training.py": "M",
    }
    assert {f.finding_kind for f in report.findings} >= {
        "python_signature_break", "typescript_signature_break", "java_signature_break",
        "schema_change", "ml_training_serving_skew",
    }
    assert (index.read_bytes(), git(repo, "rev-parse", "HEAD")) == before[1:]
    assert git(repo, "status", "--porcelain") == before[0]
    (repo / "service.py").write_text("def serve(x): return x\ndef caller(): return serve(1)\n")
    again = compare_repository(reader, "HEAD", None, working_tree=True)
    assert again.working_tree_digest != report.working_tree_digest
    assert all(f.finding_kind != "python_signature_break" for f in again.findings)


def test_preview_interfaces(dirty_repository, tmp_path, monkeypatch):
    repo = dirty_repository
    args = ["history", "compare", "--working-tree", "--base", "HEAD", "--repo", str(repo)]
    cli = CliRunner().invoke(app, [*args, "--format", "json"])
    assert cli.exit_code == 0, cli.output
    payload = json.loads(cli.output)
    assert payload["comparison_mode"] == "working_tree"
    assert "Release sign-off requires a committed comparison" in payload["preview_note"]
    assert CliRunner().invoke(app, [*args, "HEAD"]).exit_code == 2
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    body = {"repo_path": str(repo), "base": "HEAD", "working_tree": True}
    response = client.post("/v1/compare", json=body)
    assert response.status_code == 201, response.text
    for field in ("working_tree_digest", "preview_note"):
        assert response.json()["report"][field] == payload[field]
    assert client.post("/v1/compare", json={**body, "head": "HEAD"}).status_code == 422
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path / "reports"))
    dashboard = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"
    ui = testing.AppTest.from_file(str(dashboard), default_timeout=45).run()
    next(field for field in ui.text_input if field.label == "Local repository path").set_value(
        str(repo)
    )
    ui.toggle(key="working_tree").set_value(True).run()
    next(button for button in ui.button if button.label == "Run comparison").click().run()
    assert not ui.exception and not ui.error
    assert any("Working-tree preview" in warning.value for warning in ui.warning)
    identity = response.json()["report"]["report_id"]
    endpoint = f"/api/v1/reports/{identity}/evidence-diff"
    assert client.get(endpoint, params={"path": "db.sql"}).status_code == 200
    (repo / "db.sql").write_text("CREATE TABLE public.inventory (id int, new_code text);")
    assert client.get(endpoint, params={"path": "db.sql"}).status_code == 400


def test_local_source_rejects_unsafe_paths_and_oversized_files(tmp_path):
    (tmp_path / "big.py").write_bytes(b" " * 12)
    for path in ("../outside.py", "C:/outside.py", ".git/config", "big.py"):
        with pytest.raises(HistoryError):
            local_source(tmp_path, path, limit=5)


def test_windows_handle_must_resolve_under_checkout(tmp_path):
    import os

    if os.name != "nt":
        pytest.skip("Windows uses handle-based source containment")
    root = tmp_path / "checkout"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("outside")
    inside = root / "inside.py"
    inside.write_text("inside")
    with outside.open("rb") as foreign, inside.open("rb") as local:
        assert not _windows_handle_in_checkout(foreign.fileno(), root)
        assert _windows_handle_in_checkout(local.fileno(), root)


def test_sparse_checkout_does_not_infer_deletion_from_omitted_sources(repository):
    repo, _, _ = repository
    (repo / "included").mkdir()
    (repo / "omitted").mkdir()
    app_file = repo / "included/app.py"
    gone = repo / "included/gone.py"
    hidden = repo / "omitted/schema.sql"
    app_file.write_text('def read(cur): cur.execute("SELECT id FROM public.accounts")')
    gone.write_text("def retire(): pass")
    hidden.write_text("CREATE TABLE public.accounts (id int);")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Sparse fixture")
    git(repo, "sparse-checkout", "set", "included")
    assert not hidden.exists()
    app_file.write_text(app_file.read_text() + "\n# Local edit")
    gone.unlink()
    report = compare_repository(GitReader(repo), "HEAD", None, working_tree=True)
    assert report.coverage == "partial"
    assert {(change.kind, change.new_path or change.old_path) for change in report.files} == {
        ("M", "included/app.py"), ("D", "included/gone.py"),
    }
    assert not report.findings
    assert any(item.file == "omitted/schema.sql" and item.rule_id == "snapshot.skipped"
               for item in report.diagnostics)
