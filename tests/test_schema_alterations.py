import pytest

from impactanalyser.history.alterations import safe_additions
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.models import FileDelta
from impactanalyser.history.snapshot import SourceSnapshot, _analyze
from impactanalyser.linking.resolver import link_adapters


def snapshot(files):
    results = tuple(_analyze(content, path) for path, content in files.items())
    assert all(results)
    return SourceSnapshot(link_adapters(results), results, (), files)


PG = {
    "schema.sql": "CREATE TABLE public.t (id integer, name text)",
    "app.py": 'def read(cur):\n    cur.execute("SELECT id FROM public.t")',
}


@pytest.mark.parametrize(
    ("path", "source", "operation"),
    [
        ("flyway/sql/V2__ddl.sql", "ALTER TABLE public.t DROP COLUMN id", "DROP_COLUMN"),
        (
            "flyway/sql/V2__ddl.sql",
            "ALTER TABLE public.t RENAME COLUMN id TO newid",
            "RENAME_COLUMN",
        ),
        (
            "flyway/sql/V2__ddl.sql",
            "ALTER TABLE public.t ALTER COLUMN id TYPE text",
            "ALTER_COLUMN",
        ),
        (
            "flyway/sql/V2__ddl.sql",
            "ALTER TABLE public.t ALTER COLUMN id SET NOT NULL",
            "ALTER_COLUMN",
        ),
        ("flyway/sql/V2__ddl.sql", "DROP TABLE public.t", "DROP_TABLE"),
        (
            "alembic/versions/2.py",
            'def upgrade():\n    op.drop_column("t","id",schema="public")',
            "DROP_COLUMN",
        ),
        (
            "alembic/versions/2.py",
            'def upgrade():\n    op.alter_column("t","id",schema="public",new_column_name="newid")',
            "RENAME_COLUMN",
        ),
        (
            "liquibase/changelog.yaml",
            "databaseChangeLog:\n- changeSet:\n    changes:\n"
            "    - addNotNullConstraint: {schemaName: public, tableName: t, columnName: id}",
            "ALTER_COLUMN",
        ),
        (
            "liquibase/changelog.yaml",
            "databaseChangeLog:\n- changeSet:\n    changes:\n"
            "    - modifyDataType: {schemaName: public, tableName: t, "
            "columnName: id, newDataType: text}",
            "ALTER_COLUMN",
        ),
    ],
)
def test_new_qualified_migration_impacts_surviving_consumer(path, source, operation):
    findings, _ = compare_sources(snapshot(PG), snapshot({**PG, path: source}))
    assert any(
        f["rule_id"].endswith("PLANNED_" + operation)
        and f["certainty"] == "inferred"
        and f["evidence"][-1]["file"] == path
        for f in findings
    )


def test_ambiguous_migration_target_and_downgrade():
    path = "alembic/versions/2.py"
    source = (
        'def upgrade():\n    op.drop_column("t","id")\n'
        'def downgrade():\n    op.drop_table("t",schema="public")'
    )
    findings, issues = compare_sources(snapshot(PG), snapshot({**PG, path: source}))
    assert not findings
    assert [i.rule_id for i in issues].count("migration.unverified_change") == 1


@pytest.mark.parametrize(
    ("new_sql", "action"),
    [
        ("DROP VIEW public.v", "DROP_VIEW"),
        ("CREATE OR REPLACE VIEW public.v AS SELECT name FROM public.t", "REPLACE_VIEW"),
    ],
)
def test_view_migration_uses_observed_consumer(new_sql, action):
    base = {
        **PG,
        "view.sql": "CREATE VIEW public.v AS SELECT id FROM public.t",
        "app.py": 'def read(cur):\n    cur.execute("SELECT id FROM public.v")',
    }
    findings, _ = compare_sources(snapshot(base), snapshot({**base, "flyway/V2__v.sql": new_sql}))
    assert any(
        f["target_id"] == "pg://public/v/view" and f["rule_id"].endswith(action) for f in findings
    )


def test_oracle_view_replacement_preserves_qualified_ownership():
    base = {
        "oracle/t.sql": "CREATE TABLE HR.T (id number); CREATE TABLE HR.U (id number);",
        "oracle/v.sql": "CREATE VIEW HR.V AS SELECT * FROM HR.T;",
        "oracle/s.sql": "CREATE SYNONYM HR.S FOR HR.V;",
    }
    head = {**base, "oracle/v.sql": "CREATE OR REPLACE VIEW HR.V AS SELECT * FROM HR.U;"}
    findings, _ = compare_sources(snapshot(base), snapshot(head))
    assert any(
        f["target_id"] == "oracle://HR/V/view" and f["consumer_id"] == "oracle://HR/S/synonym"
        for f in findings
    )


@pytest.mark.parametrize(
    ("replacement", "impact"),
    [
        ("id VARCHAR2(80)", True),
        ("id NUMBER NOT NULL", True),
        ("newid NUMBER", True),
        ("other NUMBER", True),
        ("ID NUMBER, extra NUMBER", False),
        ("ID NUMBER", False),
    ],
)
def test_oracle_snapshot_contracts(replacement, impact):
    base = {
        "oracle/schema.sql": "CREATE TABLE HR.T (id NUMBER);",
        "proc.pls": "DECLARE\n x HR.T.id%TYPE;\nBEGIN NULL; END;",
    }
    head = {**base, "oracle/schema.sql": f"CREATE TABLE hr.t ({replacement});"}
    findings, _ = compare_sources(snapshot(base), snapshot(head))
    assert bool(findings) is impact
    assert all(f["target_id"] == "oracle://HR/T/column/ID" for f in findings)


@pytest.mark.parametrize(
    ("extra", "safe"),
    [
        (", nickname TEXT", True),
        (", nickname TEXT NOT NULL", False),
        (", nickname TEXT DEFAULT 'x'", False),
        ("", False),
    ],
)
def test_positive_additive_proof(extra, safe):
    head = {**PG, "schema.sql": f"CREATE TABLE PUBLIC.t (ID integer, name text{extra})"}
    delta = FileDelta(
        child="head",
        parent="base",
        kind="M",
        old_path="schema.sql",
        new_path="schema.sql",
        old_blob=None,
        new_blob=None,
    )
    assert bool(safe_additions(snapshot(PG), snapshot(head), [delta])) is safe
