import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from impactanalyser.cli.main import app


def test_scan_python_outside_cwd_uses_file_parent(tmp_path, monkeypatch):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    path = tmp_path / "example.py"
    path.write_text("def sample(): pass\n", encoding="utf-8")
    monkeypatch.chdir(cwd)

    result = CliRunner().invoke(app, ["scan-python", str(path)])

    assert result.exit_code == 0, result.output
    (definition,) = json.loads(result.stdout)
    assert definition["id"] == "py://example:sample"
    assert definition["source_file"] == "example.py"


def test_scan_python_inside_cwd_preserves_qualified_id(tmp_path, monkeypatch):
    package = tmp_path / "pkg"
    package.mkdir()
    path = package / "example.py"
    path.write_text("def sample(): pass\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["scan-python", "pkg/example.py"])

    assert result.exit_code == 0, result.output
    (definition,) = json.loads(result.stdout)
    assert definition["id"] == "py://pkg.example:sample"
    assert definition["source_file"] == "pkg/example.py"


def test_scan_python_infers_nested_src_project_root(tmp_path, monkeypatch):
    app_root = tmp_path / "repo" / "apps" / "merchant-api"
    project = app_root / "src" / "merchant_api" / "db"
    project.mkdir(parents=True)
    (app_root / "pyproject.toml").touch()
    source = project / "queries.py"
    source.write_text("def find(): pass\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["scan-python", str(source)])

    assert result.exit_code == 0, result.output
    (definition,) = json.loads(result.stdout)
    assert definition["id"] == "py://merchant_api.db.queries:find"
    assert definition["source_file"] == "src/merchant_api/db/queries.py"


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("outside", "outside the specified root"),
        ("missing", "file not found"),
        ("unreadable", "cannot read file"),
    ],
)
def test_scan_python_file_errors(tmp_path, monkeypatch, case, message):
    root = tmp_path / "root"
    root.mkdir()
    path = (tmp_path if case == "outside" else root) / "example.py"
    if case != "missing":
        path.write_text("def sample(): pass\n", encoding="utf-8")
    if case == "unreadable":
        original = Path.read_text

        def deny_read(file, *args, **kwargs):
            if file == path:
                raise PermissionError("test file access denied")
            return original(file, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", deny_read)

    result = CliRunner().invoke(app, ["scan-python", str(path), "--root", str(root)])

    assert result.exit_code == 1
    assert message in result.stderr
    assert result.stdout == ""
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
