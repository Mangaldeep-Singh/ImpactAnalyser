import json

from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app


def test_profile_cli_uses_committed_ref_and_detects_unsupported(repository):
    repo, base, _ = repository
    files = {
        "worker.py": "def run(): pass\n",
        "schema.sql": "CREATE TABLE billing.accounts (id int);\n",
        "client.ts": "export const ready = true;\n",
        "worker.sh": "#!/bin/sh\n",
        "settings.yaml": "example: true\n",
    }
    for name, source in files.items():
        (repo / name).write_text(source, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add language fixtures")
    (repo / "untracked.go").write_text("package main\n", encoding="utf-8")
    before = git(repo, "status", "--short")
    runner = CliRunner()

    def profile(ref):
        command = runner.invoke(app, ["profile", str(repo), "--ref", ref, "--format", "json"])
        assert command.exit_code == 0, command.output
        return json.loads(command.output)

    result = profile("HEAD")
    assert result["commit_sha"] == git(repo, "rev-parse", "HEAD")
    assert {
        (item["key"], item["file_count"], item["layer"]) for item in result["supported_languages"]
    } == {("python", 1, "backend"), ("postgresql", 1, "database")}
    assert {(item["key"], item["file_count"]) for item in result["unsupported_languages"]} == {
        ("typescript", 1),
        ("shell", 1),
    }
    assert not profile(base)["supported_languages"]
    assert git(repo, "status", "--short") == before


def test_compare_language_filter_is_partial_and_cli_matches_api(repository, tmp_path):
    repo, _, _ = repository
    (repo / "worker.py").write_text("def run(): pass\n", encoding="utf-8")
    (repo / "schema.sql").write_text(
        "CREATE TABLE billing.accounts (id int);\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "introduce supported source")
    params = {"repo_path": str(repo), "base": "main", "head": "main"}
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    default = client.post("/v1/compare", json=params)
    assert default.status_code == 201, default.text
    assert default.json()["report"]["coverage"] == "complete"
    selected = client.post("/v1/compare", json={**params, "languages": ["python", "postgresql"]})
    assert selected.status_code == 201, selected.text
    assert selected.json()["report"]["diagnostics"] == default.json()["report"]["diagnostics"]

    filtered = client.post("/v1/compare", json={**params, "languages": ["python"]})
    assert filtered.status_code == 201, filtered.text
    report = filtered.json()["report"]
    assert report["coverage"] == "partial"
    assert {(item["rule_id"], item["file"]) for item in report["diagnostics"]} == {
        ("snapshot.language_scope", "schema.sql"),
    }
    cli = CliRunner().invoke(
        app,
        [
            "history",
            "compare",
            "main",
            "--repo",
            str(repo),
            "--languages",
            "python",
            "--format",
            "json",
        ],
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["diagnostics"] == report["diagnostics"]
    assert (
        client.post("/v1/compare", json={**params, "languages": ["typescript"]}).status_code == 422
    )

    empty = client.post("/v1/compare", json={**params, "languages": []})
    assert empty.status_code == 201, empty.text
    assert empty.json()["report"]["coverage"] == "partial"
    assert {item["file"] for item in empty.json()["report"]["diagnostics"]} == {
        "schema.sql",
        "worker.py",
    }
    invalid = CliRunner().invoke(
        app,
        ["history", "compare", "main", "--repo", str(repo), "--languages", "typescript"],
    )
    assert invalid.exit_code == 2
    assert "Unsupported language filter" in invalid.output
