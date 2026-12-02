from pathlib import Path

from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres

ROOT = Path(__file__).parent / "fixtures" / "multi_app"


def test_five_adapters_keep_multi_app_source_evidence():
    occurrences = {}
    for file in sorted(ROOT.glob("apps/*/src/shared/customer.py")):
        path = file.relative_to(ROOT)
        result = analyze_python(file.read_text("utf-8"), path)
        node = next(n for n in result.nodes if n.id == "py://shared.customer:load")
        assert node.evidence[0].file == path.as_posix()
        occurrences[path.parts[1]] = [r.symbol for r in result.references]
    assert occurrences == {
        "analytics": ["SELECT id FROM analytics.customer"],
        "billing": ['SELECT "ExternalRefId" FROM billing.customer'],
    }
    schema = "db/schema.sql"
    postgres = analyze_postgres((ROOT / schema).read_text("utf-8"), schema)
    column = next(n for n in postgres.nodes if n.id == "pg://billing/customer/column/ExternalRefId")
    assert column.evidence[0].line == 3
    path_sql = "oracle/report.pls"
    oracle = analyze_oracle((ROOT / path_sql).read_text("utf-8"), path_sql)
    dynamic = next(b for b in oracle.boundaries if b.evidence[0].rule_id == "oracle.dynamic_sql")
    assert (dynamic.evidence[0].line, dynamic.evidence[0].certainty) == (2, "unknown")
    spec = "api/openapi.yaml"
    api = analyze_openapi((ROOT / spec).read_text("utf-8"), spec)
    assert [n.id for n in api.nodes] == ["api://GET:/customers"]
    migration = "flyway/sql/V2__nickname.sql"
    changes = analyze_migration((ROOT / migration).read_text("utf-8"), migration, "flyway")
    assert [n.metadata["operation"] for n in changes.nodes if "operation" in n.metadata] == [
        "add_column"
    ]
