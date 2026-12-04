import pytest

from impactanalyser.history.alterations import safe_additions
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.models import FileDelta
from impactanalyser.history.replay import replay_schema
from impactanalyser.history.snapshot import SourceSnapshot, _analyze
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.oracle.source import analyze_oracle


def _snapshot(sources):
    results = [
        result
        for path, source in sources.items()
        if (result := _analyze(source, path, sources)) is not None
    ]
    result = replay_schema(results, sources)
    results.append(result)
    return SourceSnapshot(link_adapters(results), tuple(results), (), sources)


def test_alembic_context_order_and_nullable_addition():
    sources = {
        "alembic.ini": "sqlalchemy.url = postgresql+psycopg://fixture",
        "alembic/versions/z.py": """
revision = "base"
down_revision = None
def upgrade():
    op.create_table("accounts", sa.Column("id", sa.Integer()), schema="billing")
def downgrade():
    op.drop_table("accounts", schema="billing")
""",
    }
    path = "alembic/versions/a.py"
    head = _snapshot(
        {
            **sources,
            path: """
revision = "next"
down_revision = "base"
def upgrade():
    op.add_column("accounts", sa.Column("note", sa.String(), nullable=True), schema="billing")
def downgrade():
    op.drop_column("accounts", "note", schema="billing")
""",
        }
    )
    evidence = next(n for n in head.linked.nodes if n.id.endswith("/column/note")).evidence[0]
    assert (evidence.file, evidence.line) == (path, 5)
    base = _snapshot(sources)
    delta = FileDelta(
        parent="base",
        child="head",
        kind="A",
        old_path=None,
        new_path=path,
        old_blob=None,
        new_blob="oid",
    )
    assert safe_additions(base, head, [delta])[0].line == 5


def test_oracle_flyway_rename_order_and_multi_modify():
    sources = {
        "app/pkg.pks": "CREATE PACKAGE CORE_LEDGER.P AS END;",
        "app/flyway/V10__rename.sql": 'ALTER TABLE CORE_LEDGER.T RENAME COLUMN "Old" TO "New";',
        "app/flyway/V2__create.sql": 'CREATE TABLE CORE_LEDGER.T ("Old" NUMBER, other NUMBER);',
        "app/flyway/V11__modify.sql": (
            'ALTER TABLE CORE_LEDGER.T MODIFY ("New" NUMBER(8,4), other NOT NULL);'
        ),
    }
    head = _snapshot(sources)
    ids = {node.id for node in head.linked.nodes}
    assert "oracle://CORE_LEDGER/T/column/New" in ids
    assert "oracle://CORE_LEDGER/T/column/Old" not in ids
    changes = {
        n.metadata["target_id"]
        for n in head.linked.nodes
        if n.metadata.get("operation") == "alter_column"
    }
    assert changes == {"oracle://CORE_LEDGER/T/column/New", "oracle://CORE_LEDGER/T/column/OTHER"}


def test_liquibase_include_and_view_are_materialized():
    head = _snapshot(
        {
            "liquibase/changelog.yaml": """
databaseChangeLog:
  - include:
      file: changesets/z.sql
      relativeToChangelogFile: true
  - include:
      file: changesets/a.sql
      relativeToChangelogFile: true
""",
            "liquibase/changesets/z.sql": (
                "--liquibase formatted sql\nCREATE TABLE billing.t (id integer, payload JSONB);"
            ),
            "liquibase/changesets/a.sql": (
                "--liquibase formatted sql\nCREATE VIEW billing.v AS SELECT id FROM billing.t;"
            ),
        }
    )
    assert any(
        e.source_id == "pg://billing/v/view" and e.target_id == "pg://billing/t/column/id"
        for e in head.linked.edges
    )


def test_oracle_dynamic_boundaries_ignore_ordinary_concatenation_and_dedupe():
    result = analyze_oracle(
        """BEGIN
  RAISE_APPLICATION_ERROR(-1, 'batch=' || id);
  EXECUTE IMMEDIATE 'select ' || expression;
  OPEN c FOR sql_var;
  DBMS_SQL.PARSE(c, sql_var, DBMS_SQL.NATIVE);
END;
""",
        "body.pkb",
    )
    assert [
        b.evidence[0].line
        for b in result.boundaries
        if b.evidence[0].rule_id == "oracle.dynamic_sql"
    ] == [3, 4, 5]


def test_conflicting_migration_dialect_is_unresolved():
    result = _analyze("CREATE TABLE x.t (id NUMBER, payload JSONB);", "flyway/V1__mixed.sql", {})
    assert result is not None
    assert [b.evidence[0].rule_id for b in result.boundaries] == ["migration.dialect"]


def test_conflicting_plain_sql_is_not_routed_to_postgres():
    result = _analyze("CREATE TABLE x.t (payload JSONB);", "oracle/mixed.sql", {})
    assert not result.nodes
    assert result.boundaries[0].evidence[0].rule_id == "snapshot.dialect_conflict"


def test_oracle_synonym_exposes_changed_column_contract_as_inferred():
    base = {
        "oracle/flyway/V1__base.sql": "CREATE TABLE HR.FEE (RATE NUMBER);",
        "oracle/flyway/V2__alias.sql": "CREATE SYNONYM HR.FEE_ALIAS FOR HR.FEE;",
    }
    head = {**base, "oracle/flyway/V3__modify.sql": "ALTER TABLE HR.FEE MODIFY (RATE NUMBER(8,4));"}
    findings, _ = compare_sources(_snapshot(base), _snapshot(head))
    assert any(
        f["consumer_id"] == "oracle://HR/FEE_ALIAS/synonym"
        and f["target_id"] == "oracle://HR/FEE/column/RATE"
        and f["certainty"] == "inferred"
        for f in findings
    )


def test_flyway_skips_undo_and_runs_repeatables_after_versioned_migrations():
    result = _snapshot(
        {
            "postgres/flyway/V1__base.sql": (
                "CREATE TABLE billing.t (id integer); "
                "CREATE VIEW billing.v AS SELECT id FROM billing.t;"
            ),
            "postgres/flyway/U2__undo.sql": "DROP TABLE billing.t;",
            "postgres/flyway/R__view.sql": (
                "CREATE OR REPLACE VIEW billing.v AS SELECT id FROM billing.t;"
            ),
        }
    )
    nodes = {n.id: n for n in result.linked.nodes}
    assert "pg://billing/t/table" in nodes
    assert nodes["pg://billing/v/view"].source_file.endswith("R__view.sql")


@pytest.mark.parametrize("parent", ["missing", "child"])
def test_alembic_invalid_revision_graph_is_diagnostic(parent):
    result = _snapshot(
        {
            "postgres/alembic/versions/a.py": (
                f'revision: str = "child"\ndown_revision: str = "{parent}"\n'
                "def upgrade():\n"
                '    op.create_table("t", sa.Column("id", sa.Integer()), schema="billing")'
            ),
        }
    )
    assert "pg://billing/t/table" not in {n.id for n in result.linked.nodes}
    assert any(
        b.evidence[0].rule_id == "migration.revision_order" for b in result.linked.boundaries
    )


def test_alembic_dead_operations_and_non_column_factory_are_conservative():
    sources = {
        "postgres/alembic/versions/a.py": '''
revision: str = "base"
down_revision: str | None = None
def upgrade():
    op.execute(
        """
CREATE TABLE billing.t (id integer);
"""
    )
''',
        "postgres/alembic/versions/b.py": """
revision: str = "next"
down_revision: str = "base"
def upgrade():
    if False:
        op.drop_column("t", "id", schema="billing")
    op.add_column("t", make_column("other", make_type()), schema="billing")
""",
    }
    result = _snapshot(sources)
    nodes = {n.id: n for n in result.linked.nodes}
    evidence = nodes["pg://billing/t/column/id"].evidence[0]
    assert evidence.line == 7
    assert "pg://billing/t/column/other" not in nodes
    assert any(
        b.evidence[0].rule_id == "migration.alembic_control_flow" for b in result.linked.boundaries
    )
    assert not any(n.metadata.get("nullable_addition") for n in result.linked.nodes)
