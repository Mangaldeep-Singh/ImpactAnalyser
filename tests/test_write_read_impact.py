"""Evidence-backed regressions for changed DML and surviving consumers."""

from dataclasses import replace
from pathlib import Path

import pytest
from conftest import git
from pydantic import ValidationError

from impactanalyser.core.models import Certainty
from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.models import CompareReport, ImpactFinding
from impactanalyser.history.snapshot import SourceSnapshot, _analyze
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.python.adapter import analyze_python

PG_SCHEMA = "CREATE TABLE billing.invoices (id int, status_code text);\n"
ORACLE_SCHEMA = """
CREATE TABLE billing.invoices (id NUMBER, status_code VARCHAR2(30));
CREATE VIEW billing.invoice_status AS SELECT status_code FROM billing.invoices;
"""
PY_QUERY = """
def current_invoices(cur):
    return cur.execute('SELECT status_code FROM billing.invoices')
"""
PG_SOURCES = {
    "postgres/schema.sql": PG_SCHEMA,
    "postgres/view.sql": (
        "CREATE VIEW billing.invoice_status AS SELECT status_code FROM billing.invoices;"
    ),
    "apps/reporting/summary.sql": "SELECT status_code FROM billing.invoices;",
    "apps/merchant/src/merchant/readers.py": PY_QUERY,
    "apps/merchant/src/merchant/routes.py": (
        "from .readers import current_invoices\n\n"
        "def invoices_api(cur):\n    return current_invoices(cur)\n"
    ),
}


def _snapshot(sources):
    results = tuple(_analyze(source, path, sources) for path, source in sources.items())
    items = tuple(item for item in results if item is not None)
    return SourceSnapshot(link_adapters(items), items, (), sources)


def test_only_executed_python_reads_and_formatted_sql_survive_write():
    sources = {
        "postgres/schema.sql": PG_SCHEMA,
        "report.sql": "SELECT status_code FROM billing.invoices",
        "queries.py": (
            "from sqlalchemy import text\n"
            "REPORT_SQL = 'SELECT status_code FROM billing.invoices'\n"
            "def query_object(): return text(REPORT_SQL)\n"
            "def executed(cur): return cur.execute(text(REPORT_SQL))\n"
        ),
    }
    after = {
        **sources,
        "report.sql": "-- same read\nSELECT status_code\n  FROM billing.invoices",
        "write.sql": "UPDATE billing.invoices SET status_code = 'ARCHIVED'",
    }
    findings, _ = compare_sources(_snapshot(sources), _snapshot(after))
    writes = [f for f in findings if f["finding_kind"] == "behavioral_write_to_read"]
    names = {str(f["consumer_id"]) for f in writes}
    assert "py://queries:executed" in names
    assert "py://queries:query_object" not in names
    assert "py://queries:%3Cmodule%3E" not in names
    assert any(name.startswith("pg://statement/") for name in names)


def test_changed_writer_does_not_hide_alternate_reader_path():
    before = """def aaa_writer(cur):
    cur.execute("SELECT status_code FROM billing.invoices")
def zzz_reader(cur):
    cur.execute("SELECT status_code FROM billing.invoices")
def api(cur):
    aaa_writer(cur)
    zzz_reader(cur)
"""
    after = before.replace(
        "def zzz_reader",
        "    cur.execute(\"UPDATE billing.invoices SET status_code = 'ARCHIVED'\")\ndef zzz_reader",
    )
    sources = {"postgres/schema.sql": PG_SCHEMA, "app.py": before}
    findings, _ = compare_sources(_snapshot(sources), _snapshot({**sources, "app.py": after}))
    write = next(
        ImpactFinding.model_validate(item)
        for item in findings
        if item["consumer_id"] == "py://app:api"
        and item["finding_kind"] == "behavioral_write_to_read"
    )
    assert write.writer is not None and write.writer.writer_id == "py://app:aaa_writer"
    assert any("zzz_reader(cur)" in item.snippet for item in write.evidence)
    with pytest.raises(ValidationError, match="cannot claim confirmed"):
        ImpactFinding.model_validate(
            {
                **write.model_dump(),
                "finding_kind": "behavioral_body_change",
                "writer": None,
                "certainty": "confirmed",
            }
        )


@pytest.mark.parametrize(
    ("statement", "operation", "column"),
    [
        ("INSERT INTO billing.invoices(status_code) VALUES ('NEW')", "INSERT", True),
        ("UPDATE billing.invoices SET status_code = 'ARCHIVED'", "UPDATE", True),
        ("DELETE FROM billing.invoices WHERE status_code = 'ARCHIVED'", "DELETE", False),
        (
            "MERGE INTO billing.invoices i USING billing.stage s ON i.id = s.id "
            "WHEN MATCHED THEN UPDATE SET status_code = s.status_code",
            "MERGE",
            True,
        ),
    ],
)
@pytest.mark.parametrize("suffix", ["sql", "py"])
def test_static_mutations_emit_distinct_read_and_write_edges(statement, operation, column, suffix):
    sources = {**PG_SOURCES, "postgres/stage.sql": PG_SCHEMA.replace("invoices", "stage")}
    path = f"workers/archive.{suffix}"
    source = f"def archive_invoice(cur):\n    cur.execute({statement!r})\n"
    base, head = (
        _snapshot(sources),
        _snapshot({**sources, path: statement if suffix == "sql" else source}),
    )
    edges = [e for e in head.linked.edges if e.evidence[0].file == path]
    writes = [e for e in edges if e.metadata.get("access") == "write"]
    targets = {"pg://billing/invoices/table"}
    if column:
        targets.add("pg://billing/invoices/column/status_code")
    assert {e.target_id for e in writes} == targets
    assert {e.metadata.get("operation") for e in writes} == {operation}
    assert {e.evidence[0].line for e in writes} == {2 if suffix == "py" else 1}
    if operation == "DELETE":
        assert any(
            e.target_id.endswith("/column/status_code") and e.metadata["access"] == "read"
            for e in edges
        )
    if operation == "MERGE":
        assert any(
            e.target_id == "pg://billing/stage/table" and e.metadata["access"] == "read"
            for e in edges
        )
    findings, _ = compare_sources(base, head)
    observed = [ImpactFinding.model_validate(finding) for finding in findings]
    assert {item.target_id for item in observed} == targets
    assert {item.finding_kind for item in observed} == {"behavioral_write_to_read"}
    assert {item.certainty for item in observed} == {"inferred"}
    assert {item.writer.operation for item in observed if item.writer} == {operation}
    assert any(item.consumer_id == "py://merchant.routes:invoices_api" for item in observed)
    assert any(item.consumer_id == "pg://billing/invoice_status/view" for item in observed)
    assert any(e.file == "apps/reporting/summary.sql" for item in observed for e in item.evidence)
    assert all(item.writer.evidence.file == path for item in observed if item.writer)


def test_static_oracle_write_keeps_dynamic_boundary_and_traces_local_reads():
    runner = """
CREATE PROCEDURE billing.archive_invoice IS
BEGIN
    EXECUTE IMMEDIATE 'UPDATE billing.invoices SET status_code = ''BAD''';
    UPDATE billing.invoices SET status_code = 'ARCHIVED';
    DELETE FROM billing.invoices WHERE status_code = 'CANCELLED';
END;
/
"""
    sources = {
        "oracle/source.sql": ORACLE_SCHEMA,
        "oracle/report.pkb": """
CREATE PACKAGE BODY billing.reports AS
    PROCEDURE read_invoice IS
        current_status VARCHAR2(30);
    BEGIN
        SELECT status_code INTO current_status FROM billing.invoices;
    END read_invoice;
END reports;
/
""",
    }
    head = _snapshot({**sources, "oracle/archive.pls": runner})
    findings, diagnostics = compare_sources(_snapshot(sources), head)
    assert any(d.rule_id == "oracle.dynamic_sql" and d.line == 4 for d in diagnostics)
    assert {
        (item["writer"]["operation"], item["writer"]["evidence"]["line"]) for item in findings
    } == {("UPDATE", 5), ("DELETE", 6)}
    assert {item["consumer_id"] for item in findings} == {
        "oracle://BILLING/INVOICE_STATUS/view",
        "oracle://BILLING/REPORTS/package_body/procedure/READ_INVOICE",
    }


def test_unknown_reader_hop_never_upgrades_when_existing_write_changes():
    path = "postgres/archive.sql"
    write = "UPDATE billing.invoices SET status_code='OLD';"
    base = _snapshot({**PG_SOURCES, path: write})
    head = _snapshot({**PG_SOURCES, path: write.replace("'OLD'", "'ARCHIVED'")})
    unknown_head = replace(
        head,
        linked=replace(
            head.linked,
            edges=tuple(
                edge.model_copy(update={"certainty": Certainty.UNKNOWN})
                if edge.relationship == "calls"
                else edge
                for edge in head.linked.edges
            ),
        ),
    )
    findings, _ = compare_sources(base, unknown_head)
    callers = [
        item for item in findings if item["consumer_id"] == "py://merchant.routes:invoices_api"
    ]
    assert callers
    assert {item["certainty"] for item in callers} == {"unknown"}


def test_sqlalchemy_static_writes_only_when_executed():
    writer = """
from sqlalchemy import update as change, delete
from .models import Invoice as Model
def archive_invoice(session, invoice_id):
    ignored = change(Model).values(stage='IGNORED')
    session.execute(change(Model).where(Model.id == invoice_id).values(stage='ARCHIVED'))
    session.execute(delete(Model).where(Model.id == invoice_id))
    invoice = Model(id=invoice_id)
    session.delete(invoice)
"""
    sources = {
        **PG_SOURCES,
        "merchant/models.py": """
from sqlalchemy import Column
class Invoice:
    __tablename__ = 'invoices'
    __table_args__ = {'schema': 'billing'}
    stage = Column('status_code')
""",
    }
    head = _snapshot({**sources, "merchant/jobs.py": writer})
    writes = [edge for edge in head.linked.edges if edge.metadata.get("access") == "write"]
    assert {(e.metadata["operation"], e.target_id, e.evidence[0].line) for e in writes} == {
        ("UPDATE", "pg://billing/invoices/table", 6),
        ("UPDATE", "pg://billing/invoices/column/status_code", 6),
        ("DELETE", "pg://billing/invoices/table", 7),
        ("DELETE", "pg://billing/invoices/table", 9),
    }


def test_inert_and_dynamic_python_and_additive_ddl_do_not_emit_write_findings():
    source = """
from sqlalchemy import text
EXPERIMENT_SQL = "UPDATE billing.invoices SET status_code = 'DRAFT'"
def preview(cur):
    return cur.execute('SELECT id FROM billing.invoices')
def dynamic(cur, table):
    cur.execute(f"DELETE FROM {table}")
def inert():
    return text("DELETE FROM billing.invoices")
"""
    observations = analyze_python(source, Path("helpers.py"))
    assert any(e.evidence[0].rule_id == "python.sql_dynamic" for e in observations.boundaries)
    head = _snapshot(
        {
            **PG_SOURCES,
            "helpers.py": source,
            "postgres/schema.sql": PG_SCHEMA.replace("text", "text, metadata text"),
        }
    )
    assert not any(e.metadata.get("access") == "write" for e in head.linked.edges)
    assert not compare_sources(_snapshot(PG_SOURCES), head)[0]


def test_writer_formatting_and_disappearing_readers_do_not_create_findings():
    path = "archive.sql"
    write = "UPDATE billing.invoices SET status_code='ARCHIVED';"
    base = {**PG_SOURCES, path: write}
    formatting = "\n-- unchanged\nupdate   BILLING.INVOICES set STATUS_CODE = 'ARCHIVED';"
    assert not compare_sources(_snapshot(base), _snapshot({**base, path: formatting}))[0]
    assert not compare_sources(
        _snapshot(PG_SOURCES), _snapshot({"postgres/schema.sql": PG_SCHEMA, path: write})
    )[0]


def test_migration_writes_are_forward_only_and_dialect_is_explicit():
    sql = "UPDATE billing.invoices SET status_code = 'ARCHIVED';"
    forward = analyze_migration(sql, "postgres/flyway/V2__archive.sql", "flyway")
    rollback = analyze_migration(sql, "postgres/flyway/U2__archive.sql", "flyway")
    assert {ref.metadata.get("access") for ref in forward.references} == {"write"}
    assert not rollback.references
    snapshots = _snapshot(PG_SOURCES)
    linked = link_adapters([*snapshots.results, forward])
    assert {edge.target_id for edge in linked.edges if edge.metadata.get("access") == "write"} == {
        "pg://billing/invoices/table",
        "pg://billing/invoices/column/status_code",
    }


def test_revision_report_round_trip_keeps_writer_distinct_from_reader_hops(repository):
    repo, _, _ = repository
    for path, text in PG_SOURCES.items():
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "reader source")
    git(repo, "checkout", "-b", "archive")
    (repo / "archive.py").write_text(
        "def archive_invoice(cur):\n"
        "    cur.execute(\"UPDATE billing.invoices SET status_code = 'ARCHIVED'\")\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "writer source")
    report = compare_repository(GitReader(repo), "main", "archive")
    restored = CompareReport.model_validate_json(report.as_json())
    assert restored == report
    assert restored.graph is not None and restored.graph.paths
    assert any(len(path.edge_ids) == 2 for path in restored.graph.paths)
    assert {item.revision for edge in restored.graph.edges for item in edge.evidence} == {
        "base",
        "head",
    }
    assert all(item.file != "archive.py" for edge in restored.graph.edges for item in edge.evidence)
    assert {item.writer.evidence.file for item in restored.findings if item.writer} == {
        "archive.py"
    }
