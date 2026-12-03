from pathlib import Path

import pytest

from impactanalyser.inventory import scan_repository


def test_clearledger_inventory():
    root = Path(__file__).resolve().parents[2] / "ClearLedger"
    if not root.exists():
        pytest.skip("Sibling ClearLedger checkout unavailable")
    report = scan_repository(root, exclusions=(".aws", ".ssh", "credentials.json", "secrets"))
    kinds = {item.file_type for item in report.files}
    assert {"python", "oracle_plsql", "sql", "openapi"} <= kinds
    assert {"alembic", "flyway", "liquibase"} <= {item.migration for item in report.files}
    errors = {failure.path: failure.parser for failure in report.parse_failures}
    assert errors.get("edge_cases/non_utf8_legacy.sql") == "utf8"
    assert errors.get("edge_cases/broken_syntax.py") == "python"
