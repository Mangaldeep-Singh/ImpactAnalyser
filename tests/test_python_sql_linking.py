from pathlib import Path

import pytest

from impactanalyser.core.models import Certainty
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.replay import replay_schema
from impactanalyser.history.snapshot import SourceSnapshot, _analyze
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


def test_literal_bindings_preserve_alias_namespace_and_physical_source_lines():
    source = '''from sqlalchemy import text, select
from typing import Any
QUERY = """
SELECT b.status_flag
FROM billing.accounts b JOIN analytics.accounts a ON a.id = b.id
WHERE a.status_flag = %(status)s
"""

def fetch(cur):
    cur.execute(text(QUERY))
    local = "SELECT status_flag FROM billing.accounts"
    cur.execute(local)
    cur.execute(select(Account).where(Account.id == 1))
'''
    sql = """CREATE TABLE billing.accounts(id int, status_flag text);
CREATE TABLE analytics.accounts(id int, status_flag text);"""
    observed = analyze_python(source, Path("query.py"))
    snapshot = link_adapters([analyze_postgres(sql, "schema.sql"), observed])
    assert not snapshot.diagnostics and not snapshot.boundaries
    statuses = {
        (edge.target_id, edge.evidence[0].line, edge.certainty)
        for edge in snapshot.edges
        if edge.source_id == "py://query:fetch" and edge.target_id.endswith("/status_flag")
    }
    assert statuses == {
        ("pg://billing/accounts/column/status_flag", 4, Certainty.CONFIRMED),
        ("pg://analytics/accounts/column/status_flag", 6, Certainty.CONFIRMED),
        ("pg://billing/accounts/column/status_flag", 11, Certainty.CONFIRMED),
    }


def test_unqualified_join_projection_retains_coverage_gap():
    schema = analyze_postgres(
        "CREATE TABLE billing.a (id int); CREATE TABLE billing.b (id int);", "schema.sql"
    )
    query = analyze_python(
        'cur.execute("SELECT id FROM billing.a a JOIN billing.b b ON a.id = b.id")',
        Path("query.py"),
    )
    linked = link_adapters([schema, query])
    assert any(d.reason == "unsupported_sql" for d in linked.diagnostics)
    assert any(edge.target_id == "pg://billing/a/table" for edge in linked.edges)


def test_reassigned_and_shadowed_sql_names_are_not_resolved():
    source = """QUERY = "SELECT id FROM billing.accounts"
def first(cur, QUERY):
    cur.execute(QUERY)
def second(cur):
    SQL = "SELECT id FROM billing.accounts"
    if cur:
        SQL = build()
    cur.execute(SQL)
"""
    result = analyze_python(source, Path("query.py"))
    assert [(issue.evidence[0].rule_id, issue.evidence[0].line) for issue in result.boundaries] == [
        ("python.sql_name", 3),
        ("python.sql_name", 8),
    ]


@pytest.mark.parametrize(
    "options", ['{"schema": "billing"}', '(Index("ix", "id"), {"schema": "billing"})']
)
def test_sqlalchemy_table_args_scope_with_duplicate_schema_names(options):
    source = f"""class Account:
    __tablename__ = "accounts"
    __table_args__ = {options}
    status_flag = mapped_column(String(20))
"""
    sql = """CREATE TABLE billing.accounts(id int, status_flag text);
CREATE TABLE analytics.accounts(id int, status_flag text);"""
    linked = link_adapters(
        [
            analyze_python(source, Path("model.py")),
            analyze_postgres(sql, "schema.sql"),
        ]
    )
    references = {edge.target_id for edge in linked.edges if edge.relationship == "references"}
    assert references == {"pg://billing/accounts/table", "pg://billing/accounts/column/status_flag"}


def test_openapi_routing_uses_the_top_level_key():
    assert (
        _analyze('{"notes": "openapi", "report": {"openapi": "3.0.0"}}', "ground_truth.json")
        is None
    )
    assert _analyze('{"paths": {}, "openapi": "3.0.3"}', "service.json") is not None


def test_replay_proves_qualified_removal_despite_unrelated_migration_boundary():
    base_files = {
        "alembic.ini": "sqlalchemy.url = postgresql+psycopg://fixture",
        "alembic/versions/001.py": """
revision = "1"
down_revision = None
def upgrade():
    op.create_table("accounts", sa.Column("status", sa.Text()), schema="billing")
    op.create_index("ix_status", "accounts", ["status"], schema="billing")
""",
        "consumer.py": (
            'QUERY = "SELECT status FROM billing.accounts"\ndef read(cur): cur.execute(QUERY)\n'
        ),
    }
    path = "alembic/versions/002.py"
    head_files = {
        **base_files,
        path: """
revision = "2"
down_revision = "1"
def upgrade():
    op.drop_column("accounts", "status", schema="billing")
""",
    }

    def snapshot(files):
        results = [
            result
            for name, value in files.items()
            if (result := _analyze(value, name, files)) is not None
        ]
        results.append(replay_schema(results, files))
        return SourceSnapshot(link_adapters(results), tuple(results), (), files)

    findings, diagnostics = compare_sources(snapshot(base_files), snapshot(head_files))
    assert any(d.rule_id == "migration.alembic_unsupported" for d in diagnostics)
    finding = next(item for item in findings if item["consumer_id"] == "py://consumer:read")
    assert finding["certainty"] == "confirmed"
    assert finding["target_id"] == "pg://billing/accounts/column/status"
    assert any(e["file"] == path and e["line"] == 5 for e in finding["evidence"])
