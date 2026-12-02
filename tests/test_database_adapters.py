import pytest

from impactanalyser.core.models import AdapterResult
from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.sql.postgres import analyze_postgres


def test_postgres_ddl_names_and_lines():
    source = """-- header
CREATE TABLE App."Orders" (
  "ExternalRefId" TEXT,
  RawId INT
);
ALTER TABLE App."Orders" ADD COLUMN Extra TEXT;
CREATE VIEW App.list AS SELECT "ExternalRefId" FROM App."Orders";
"""
    result = analyze_postgres(source, "schema.sql")
    nodes = {node.id: node.source_line for node in result.nodes}
    assert nodes["pg://app/Orders/column/ExternalRefId"] == 3
    assert nodes["pg://app/Orders/column/rawid"] == 4
    assert nodes["pg://app/Orders/column/extra"] == 6
    assert nodes["pg://app/list/view"] == 7
    assert result.edges and not result.boundaries
    assert AdapterResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    "source,tables",
    [
        ("SELECT A.id FROM Public.A JOIN B ON B.id=A.id", {"a", "b"}),
        ("INSERT INTO Public.A SELECT * FROM B", {"a", "b"}),
        ("UPDATE Public.A SET id=2 FROM B WHERE A.id=B.id", {"a", "b"}),
        ("DELETE FROM Public.A USING B WHERE A.id=B.id", {"a", "b"}),
        ("WITH local AS (SELECT id FROM Public.A) SELECT id FROM local", {"a"}),
    ],
)
def test_postgres_dml_keeps_base_tables_unresolved(source, tables):
    result = analyze_postgres(source, "query.sql")
    refs = [r for r in result.references if r.expected_types == ["table"]]
    assert {ref.symbol for ref in refs} == tables
    assert next(ref for ref in refs if ref.symbol == "a").namespace_hint == "pg://public/a"
    if "b" in tables:
        assert next(ref for ref in refs if ref.symbol == "b").namespace_hint is None


def test_postgres_malformed_and_unqualified_ddl():
    result = analyze_postgres("SELECT ( ;\nCREATE TABLE Thing (id int);\nDROP TABLE x", "bad.sql")
    assert [b.evidence[0].line for b in result.boundaries] == [1, 2, 3]
    assert any(r.symbol == "thing" for r in result.references)


def test_oracle_conservative_observations():
    source = """CREATE TABLE HR.Customer (
  "ExternalRefId" VARCHAR2(100)
);
CREATE VIEW HR.V AS SELECT * FROM HR.Customer@Remote;
CREATE SYNONYM HR.Short FOR HR.Customer;
CREATE TRIGGER HR.T BEFORE INSERT ON HR.Customer BEGIN NULL; END;
CREATE PROCEDURE HR.P AS BEGIN NULL; END;
CREATE FUNCTION HR.F RETURN NUMBER AS BEGIN RETURN 1; END;
CREATE PACKAGE HR.Pkg AS
  PROCEDURE work;
  FUNCTION rate RETURN NUMBER;
  ref HR.Customer."ExternalRefId"%TYPE;
  rec HR.Customer%ROWTYPE;
END;
CREATE PACKAGE BODY HR.Pkg AS
  PROCEDURE work IS BEGIN
    EXECUTE IMMEDIATE 'SELECT * FROM ' || table_name;
    DBMS_SQL.PARSE(c, sql_text, 1);
  END;
END;
"""
    result = analyze_oracle(source, "package.pkb")
    assert {
        "oracle://HR/CUSTOMER/column/ExternalRefId",
        "oracle://HR/V/view",
        "oracle://HR/SHORT/synonym",
        "oracle://HR/T/trigger",
        "oracle://HR/P/procedure",
        "oracle://HR/F/function",
        "oracle://HR/PKG/package/procedure/WORK",
        "oracle://HR/PKG/package/function/RATE",
        "oracle://HR/PKG/package_body",
    } <= {n.id for n in result.nodes}
    assert {r.symbol for r in result.references} >= {
        "Remote",
        'HR.Customer."ExternalRefId"',
        "HR.Customer",
    }
    dynamic_lines = {
        b.evidence[0].line
        for b in result.boundaries
        if b.evidence[0].rule_id == "oracle.dynamic_sql"
    }
    assert dynamic_lines == {17, 18}
    assert any(b.evidence[0].rule_id == "oracle.partial_grammar" for b in result.boundaries)


def test_oracle_does_not_use_literals_or_comments_as_code():
    source = "-- EXECUTE IMMEDIATE\nBEGIN\n x := 'DBMS_SQL';\nEND;"
    result = analyze_oracle(source, "x.pls")
    assert [b.evidence[0].rule_id for b in result.boundaries] == ["oracle.partial_grammar"]
    assert len(result.nodes) == 1
    assert analyze_oracle("CREATE TABLE HR.t (", "x.sql").boundaries
    assert analyze_oracle("CREATE TABLE t (id INT)", "x.sql").boundaries


def _operations(result):
    return [
        node.metadata["operation"]
        for node in result.nodes
        if node.node_type == "migration_operation"
    ]


def test_alembic_literal_ops_and_dynamic_boundary():
    source = """def upgrade():
    op.create_table("t", sa.Column("id", sa.Integer()))
    op.add_column("t", Column("ref", Integer()))
    op.drop_column("t", "id")
    op.alter_column("t", "ref", nullable=False)
    op.execute("ALTER TABLE t RENAME COLUMN ref TO key")
    op.execute(build())
    op.unrecognized()
"""
    result = analyze_migration(source, "migration.py", "alembic")
    assert _operations(result) == [
        "create_table",
        "add_column",
        "drop_column",
        "alter_column",
        "rename_column",
    ]
    assert [b.evidence[0].line for b in result.boundaries] == [7, 8]


@pytest.mark.parametrize("framework", ["flyway", "liquibase"])
def test_sql_migration_operations(framework):
    source = """--liquibase formatted sql
CREATE TABLE t (id int);
ALTER TABLE t ADD COLUMN ref text;
ALTER TABLE t RENAME TO t2;
ALTER TABLE t2 DROP COLUMN ref;
CREATE VIEW v AS SELECT * FROM t2;
CREATE OR REPLACE VIEW v AS SELECT id FROM t2;
DROP VIEW v;
DROP TABLE t2;
SELECT (
"""
    result = analyze_migration(source, "migration.sql", framework)
    assert _operations(result) == [
        "create_table",
        "add_column",
        "rename_table",
        "drop_column",
        "create_view",
        "replace_view",
        "drop_view",
        "drop_table",
    ]
    assert result.boundaries[0].evidence[0].line == 10


def test_liquibase_yaml_and_unsupported_include():
    source = """databaseChangeLog:
  - changeSet:
      id: first
      changes:
        - renameTable:
            oldTableName: before
            newTableName: after
        - addColumn:
            tableName: after
  - include:
      file: elsewhere.yaml
"""
    result = analyze_migration(source, "changelog.yaml", "liquibase")
    assert _operations(result) == ["rename_table", "add_column"]
    assert result.boundaries[0].evidence[0].line == 10


@pytest.mark.parametrize(
    ("source", "file", "framework"),
    [
        ("def bad(", "broken.py", "alembic"),
        ("[", "broken.yaml", "liquibase"),
        ("[]", "wrong.yaml", "liquibase"),
        ("anything", "migration.xml", "liquibase"),
    ],
)
def test_malformed_or_unsupported_migrations(source, file, framework):
    result = analyze_migration(source, file, framework)
    assert result.boundaries
    assert not _operations(result)


def test_review_postgres_aliases_and_oracle_alternative_quoting():
    invalid = analyze_postgres("SELECT x.id FROM t x JOIN u x ON TRUE", "query.sql")
    assert invalid.boundaries[0].evidence[0].rule_id == "postgres.query_scope"
    valid = analyze_postgres("SELECT a.id, b.id FROM t a JOIN u b ON a.id=b.id", "query.sql")
    assert {r.qualifier for r in valid.references if r.expected_types == ["column"]} == {"a", "b"}
    oracle = analyze_oracle(
        "BEGIN\n x := q'[it's a CREATE TABLE HR.GHOST (X NUMBER);]';\n x HR.EMP.EMAIL%TYPE;\nEND;",
        "schema.pls",
    )
    assert len(oracle.nodes) == 1
    assert oracle.references[0].certainty.value == "confirmed"
    assert oracle.references[0].evidence[0].line == 3


def test_review_migration_constraint_and_downgrade():
    result = analyze_migration("ALTER TABLE t DROP CONSTRAINT fk", "schema.sql", "flyway")
    assert result.boundaries and not _operations(result)
    result = analyze_migration(
        'def upgrade():\n    op.drop_table("x")\ndef downgrade():\n    op.create_table("x")',
        "change.py",
        "alembic",
    )
    assert [n.metadata.get("phase") for n in result.nodes[1:]] == ["upgrade", "downgrade"]


def test_postgres_insert_column_list_preserves_name_and_location():
    result = analyze_postgres('INSERT INTO App.T (\n"ExternalRefId") VALUES (1)', "x.sql")
    column = next(r for r in result.references if r.expected_types == ["column"])
    assert (column.symbol, column.namespace_hint, column.evidence[0].line) == (
        "ExternalRefId", "pg://app/t", 2,
    )
