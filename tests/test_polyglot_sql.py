"""Regression coverage for do-not-execute MySQL and SQL Server snapshots."""

from pathlib import Path

import pytest
from conftest import git
from sqlglot import exp

from impactanalyser.core.sql_source import sql_statements
from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.replay import replay_schema
from impactanalyser.history.snapshot import SourceSnapshot, _analyze
from impactanalyser.languages.registry import classify_source, profile_repository
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.sql.postgres import analyze_relational


def _snapshot(sources: dict[str, str]) -> SourceSnapshot:
    adapters = [
        artifact
        for file, source in sources.items()
        if (artifact := _analyze(source, file, sources)) is not None
    ]
    adapters.append(replay_schema(adapters, sources))
    return SourceSnapshot(link_adapters(adapters), tuple(adapters), (), sources)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("CREATE TABLE `warehouse`.`Sample` (`id` INT AUTO_INCREMENT)", "mysql"),
        ("CREATE TABLE [dbo].[Sample] ([id] int IDENTITY(1,1))", "tsql"),
        ("SELECT [Status] FROM dbo.Invoice;", "tsql"),
        ("SELECT status FROM server.db.dbo.Invoice;", "tsql"),
        ("CREATE TABLE db.t (payload JSONB)", "postgresql"),
        ("CREATE TABLE db.t (id NUMBER)", "oracle_plsql"),
    ],
)
def test_dialect_registration(sql: str, expected: str) -> None:
    assert classify_source("schema.sql", sql, {}).key == expected


@pytest.mark.parametrize(
    ("dialect", "create", "view", "rename", "drop", "target"),
    [
        (
            "mysql",
            "CREATE TABLE `billing`.`Items` (`Cost` INT, id INT)",
            "CREATE VIEW billing.summary AS SELECT `Cost` FROM `billing`.`Items`",
            "ALTER TABLE `billing`.`Items` CHANGE COLUMN `Cost` `Total` INT",
            "ALTER TABLE `billing`.`Items` DROP COLUMN `Cost`",
            "mysql://billing/Items/column/Cost",
        ),
        (
            "tsql",
            "CREATE TABLE [dbo].[Items] ([Cost] INT, id INT)",
            "CREATE VIEW dbo.summary AS SELECT [Cost] FROM [dbo].[Items]",
            "EXEC sys.sp_rename N'[dbo].[Items].[Cost]', N'Total', N'COLUMN'",
            "ALTER TABLE [dbo].[Items] DROP COLUMN [Cost]",
            "tsql://dbo/Items/column/Cost",
        ),
    ],
)
def test_new_dialect_migrations_remove_old_column(
    dialect,
    create,
    view,
    rename,
    drop,
    target,
):
    root = f"{dialect}/flyway"
    sources = {f"{root}/V1__table.sql": create, f"{root}/V2__view.sql": view}
    base = _snapshot(sources)
    assert any(edge.target_id == target for edge in base.linked.edges)
    for change in (rename, drop):
        edit = _snapshot({**sources, f"{root}/V3__change.sql": change})
        assert target not in {node.id for node in edit.linked.nodes}
        if change == rename:
            assert target.replace("/Cost", "/Total") in {node.id for node in edit.linked.nodes}
        findings, _ = compare_sources(base, edit)
        assert any(item["target_id"] == target for item in findings)


@pytest.mark.parametrize("dialect", ["mysql", "tsql"])
def test_liquibase_yaml_materializes_columns(dialect: str) -> None:
    dbms = "mysql" if dialect == "mysql" else "mssql"
    result = analyze_migration(
        f"""databaseChangeLog:
  - changeSet:
      id: fixture
      author: test
      dbms: {dbms}
      changes:
        - createTable:
            schemaName: billing
            tableName: Items
            columns:
              - column:
                  name: Cost
                  type: int
""",
        "liquibase/changelog.yaml",
        "liquibase",
        "unknown",
    )
    assert not result.boundaries
    assert any(
        n.metadata.get("target_id") == f"{dialect}://billing/Items/table" for n in result.nodes
    )


@pytest.mark.parametrize(
    ("dialect", "write", "operation"),
    [
        ("mysql", "INSERT INTO billing.Items (Cost, id) VALUES (2, 3)", "INSERT"),
        ("mysql", "UPDATE billing.Items SET Cost = 1", "UPDATE"),
        ("mysql", "DELETE FROM billing.Items WHERE id = 3", "DELETE"),
        ("tsql", "INSERT INTO billing.Items (Cost, id) VALUES (2, 3)", "INSERT"),
        ("tsql", "UPDATE billing.Items SET Cost = 1", "UPDATE"),
        ("tsql", "DELETE FROM billing.Items WHERE id = 3", "DELETE"),
        (
            "tsql",
            "MERGE INTO billing.Items AS i USING billing.Import AS s ON i.id=s.id "
            "WHEN MATCHED THEN UPDATE SET i.Cost=s.Cost",
            "MERGE",
        ),
    ],
)
def test_write_read_findings_keep_dialect_and_access(dialect, write, operation):
    sources = {
        f"{dialect}/schema.sql": (
            "CREATE TABLE billing.Items (id INT, Cost INT);"
            "CREATE TABLE billing.Import (id INT, Cost INT);"
        ),
        f"{dialect}/report.sql": "SELECT Cost FROM billing.Items;",
    }
    base = _snapshot(sources)
    head = _snapshot({**sources, f"{dialect}/writer.sql": write})
    findings, _ = compare_sources(base, head)
    assert any(
        item["finding_kind"] == "behavioral_write_to_read"
        and item["writer"]["operation"] == operation
        and item["target_id"].startswith(f"{dialect}://")
        for item in findings
    )
    assert all(not item["target_id"].startswith("pg://") for item in findings)


def test_dynamic_sql_remote_tables_and_go_are_isolated():
    mysql = analyze_relational(
        "PREPARE q FROM @query; EXECUTE q; SELECT Cost FROM billing.Items",
        "mysql/query.sql",
        "mysql",
    )
    assert [item.evidence[0].rule_id for item in mysql.boundaries] == ["mysql.dynamic_sql"] * 2
    tsql = analyze_relational(
        "CREATE TABLE [dbo].[Items] ([Cost] INT)\nGO\n"
        "SELECT [Cost] FROM [dbo].[Items]\nGO\n"
        "EXEC sys.sp_executesql @query; EXEC(@query);\n"
        "SELECT Cost FROM [Remote].[Warehouse].[dbo].[Items];\n"
        "SELECT * FROM OPENQUERY(Remote, 'SELECT * FROM dbo.Items');",
        "tsql/query.sql",
        "tsql",
    )
    assert [item.evidence[0].rule_id for item in tsql.boundaries] == [
        "tsql.dynamic_sql",
        "tsql.dynamic_sql",
        "tsql.remote_relation",
        "tsql.remote_relation",
    ]
    assert any(ref.symbol == "Cost" and ref.evidence[0].line == 3 for ref in tsql.references)


def test_flyway_infers_mysql_from_sibling_and_materializes_modify():
    sources = {
        "flyway/V1__baseline.sql": (
            "CREATE TABLE billing.Items (id INT AUTO_INCREMENT, Cost INT) ENGINE=InnoDB"
        ),
        "flyway/V2__modify.sql": "ALTER TABLE billing.Items MODIFY COLUMN Cost BIGINT",
        "flyway/V3__add.sql": "ALTER TABLE billing.Items ADD COLUMN Note VARCHAR(40)",
    }
    snapshot = _snapshot(sources)
    nodes = {node.id: node for node in snapshot.linked.nodes}
    assert "BIGINT" in nodes["mysql://billing/Items/column/Cost"].metadata["migration_alteration"]
    assert nodes["mysql://billing/Items/column/Note"].source_file == "flyway/V3__add.sql"


@pytest.mark.parametrize(
    ("dialect", "verb"), [("mysql", "MODIFY COLUMN"), ("tsql", "ALTER COLUMN")]
)
def test_native_nullability_change_is_preserved_and_impacts_existing_readers(dialect, verb):
    ddl = f"ALTER TABLE billing.items {verb} code VARCHAR(10) NOT NULL;"
    alter = next(sql_statements(ddl, dialect))[2]
    assert isinstance(alter, exp.Alter)
    assert alter.args["actions"][0].args["allow_null"] is False
    base = {
        f"flyway/{dialect}/V1__schema.sql": "CREATE TABLE billing.items (code VARCHAR(10));",
        f"{dialect}/reader.sql": "SELECT code FROM billing.items;",
    }
    findings, _ = compare_sources(
        _snapshot(base), _snapshot({**base, f"flyway/{dialect}/V2__require_code.sql": ddl}),
    )
    assert any(f["target_id"] == f"{dialect}://billing/items/column/code" for f in findings)


def test_tsql_liquibase_formatted_sql_handles_go_and_multi_column_drop():
    sources = {
        "liquibase/a.sql": (
            "--liquibase formatted sql\n--changeset demo:1 dbms:mssql\n"
            "CREATE TABLE dbo.Items (Cost int, Note varchar(40), id int)\nGO\n"
            "ALTER TABLE dbo.Items DROP COLUMN Cost,\n    Note"
        ),
    }
    snapshot = _snapshot(sources)
    assert {node.id for node in snapshot.linked.nodes if node.node_type == "column"} == {
        "tsql://dbo/Items/column/id",
    }
    assert {
        node.metadata["target_id"]: node.source_line
        for node in snapshot.linked.nodes
        if node.metadata.get("operation") == "drop_column"
    } == {
        "tsql://dbo/Items/column/Cost": 5,
        "tsql://dbo/Items/column/Note": 6,
    }


def test_committed_profile_and_cross_dialect_isolation(repository):
    repo, _, _ = repository
    files = {
        "mysql/schema.sql": "CREATE TABLE billing.Items (Cost INT)",
        "tsql/schema.sql": "CREATE TABLE billing.Items (Cost INT)",
        "tsql/query.sql": "SELECT [Cost] FROM [billing].[Items]",
    }
    for name, sql in files.items():
        path = repo / Path(name)
        path.parent.mkdir(exist_ok=True)
        path.write_text(sql, encoding="utf-8")
    git(repo, "add", "mysql", "tsql")
    git(repo, "commit", "-m", "polyglot baseline")
    start = git(repo, "rev-parse", "HEAD")
    assert {x.key: x.file_count for x in profile_repository(repo).supported_languages} == {
        "mysql": 1,
        "tsql": 2,
    }
    (repo / "tsql/schema.sql").write_text("CREATE TABLE billing.Items (id INT)", encoding="utf-8")
    git(repo, "add", "tsql/schema.sql")
    git(repo, "commit", "-m", "drop T-SQL column")
    result = compare_repository(GitReader(repo), start, "HEAD")
    assert [finding.target_id for finding in result.findings] == [
        "tsql://billing/Items/column/Cost"
    ]
