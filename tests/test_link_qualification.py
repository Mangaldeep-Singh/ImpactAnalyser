import pytest

from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.sql.postgres import analyze_postgres


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM elsewhere.billing.accounts",
        "SELECT archive.accounts.id FROM billing.accounts",
    ],
)
def test_extended_qualification_cannot_bind_to_local_relation(query):
    schema = analyze_postgres("CREATE TABLE billing.accounts (id integer)", "schema.sql")
    statement = analyze_postgres(query, "query.sql")
    linked = link_adapters([schema, statement])
    assert not any(edge.relationship == "references" for edge in linked.edges)
    assert linked.boundaries[0].evidence[0].rule_id == "postgres.extended_qualification"


def test_oracle_view_references_qualified_synonym_in_same_dialect():
    result = analyze_oracle(
        "CREATE TABLE hr.accounts (id integer);\n"
        "CREATE SYNONYM hr.visible FOR hr.accounts;\n"
        "CREATE VIEW hr.v AS SELECT * FROM hr.visible;",
        "oracle/schema.sql",
    )
    linked = link_adapters([result])
    assert {(e.source_id, e.target_id) for e in linked.edges if e.relationship == "references"} == {
        ("oracle://HR/V/view", "oracle://HR/VISIBLE/synonym"),
        ("oracle://HR/VISIBLE/synonym", "oracle://HR/ACCOUNTS/table"),
    }
