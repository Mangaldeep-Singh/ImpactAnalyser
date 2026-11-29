from pathlib import Path

import pytest
from typer.testing import CliRunner

from impactanalyser.cli.main import app
from impactanalyser.core.models import InventoryReport
from impactanalyser.inventory import scan_repository


def test_inventory(tmp_path):
    samples = {
        "alembic/versions/a.py": "raise RuntimeError()\nasync def task(): pass",
        "db/migration/V1.sql": "irrelevant syntax",
        "migrations/V2.sql": "",
        "db.changelog.xml": "",
        "x.pkb": "",
        "x.pks": "",
        "x.pls": "",
        "api.yml": "openapi: 3.1.0",
        "api.json": '{"swagger":"2.0"}',
        "misc.yaml": "a: 2",
        "bad.py": "def (",
        "bad.yaml": "[",
        ".git/hidden.py": "",
        "omit/hidden.sql": "",
    }
    for name, content in samples.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (tmp_path / "bytes.sql").write_bytes(b"\xff")
    (tmp_path / "large.py").write_bytes(b"x" * 101)
    args = ["scan", str(tmp_path), "--format", "json", "--exclude", "omit", "--max-bytes", "100"]
    first = CliRunner().invoke(app, args)
    assert first.exit_code == 0, first.exception
    assert first.stdout == CliRunner().invoke(app, args).stdout
    report = InventoryReport.model_validate_json(first.stdout)
    assert '"schema_version": "1.0"' in first.stdout
    files = {f.path: f for f in report.files}
    assert list(files) == sorted(files)
    py = files["alembic/versions/a.py"]
    assert (py.migration, py.symbols[0].source_line) == ("alembic", 2)
    assert files["db/migration/V1.sql"].migration == "flyway"
    assert files["db/migration/V1.sql"].file_type == "sql"
    assert files["migrations/V2.sql"].migration == "flyway"
    assert files["db.changelog.xml"].migration == "liquibase"
    assert all(files["x." + ext].file_type == "oracle_plsql" for ext in ("pkb", "pks", "pls"))
    assert files["api.yml"].file_type == files["api.json"].file_type == "openapi"
    assert files["misc.yaml"].file_type == "yaml"
    assert [f.path for f in report.parse_failures] == ["bad.py", "bad.yaml", "bytes.sql"]
    assert [(s.path, s.reason) for s in report.skipped_files] == [
        (".git", "excluded"),
        ("large.py", "too_large"),
        ("omit", "excluded"),
    ]


def test_link_loop(tmp_path):
    try:
        (tmp_path / "loop").symlink_to(tmp_path, target_is_directory=True)
    except OSError as exc:
        pytest.skip(str(exc))
    assert scan_repository(tmp_path).skipped_files[0].reason == "link"


def test_read_errors(tmp_path, monkeypatch):
    (tmp_path / "x.py").touch()

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(Path, "open", denied)
    assert scan_repository(tmp_path).parse_failures[0].error_type == "PermissionError"
    monkeypatch.setattr(Path, "iterdir", denied)
    assert CliRunner().invoke(app, ["scan", str(tmp_path)]).exit_code == 1


def test_invalid_roots(tmp_path):
    path = tmp_path / "absent"
    for _ in range(2):
        assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 1
        path.touch()
    assert CliRunner().invoke(app, ["scan", str(tmp_path), "--format", "xml"]).exit_code == 2
