from itertools import permutations
from pathlib import Path

import pytest

from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


@pytest.mark.parametrize(
    ("projection", "alias", "bound"),
    [
        ('"A".id', "A", False),
        ("A.id", "a", True),
        ('"A".id', '"A"', True),
        ("t.id", 't("x")', False),
    ],
)
def test_embedded_postgres_alias_qualification(projection, alias, bound):
    schema = analyze_postgres("CREATE TABLE public.t (id int)", "schema.sql")
    query = analyze_python(
        f"cur.execute({f'SELECT {projection} FROM public.t {alias}'!r})", Path("q.py")
    )
    snapshot = link_adapters([schema, query])
    assert (
        any(
            e.target_id.endswith("/column/id")
            for e in snapshot.edges
            if e.relationship == "references"
        )
        is bound
    )


def test_postgres_alias_column_list_retains_boundary():
    result = analyze_postgres("SELECT t.id FROM public.t t(id2)", "view.sql")
    assert not result.references
    assert result.boundaries[0].evidence[0].rule_id == "postgres.column_aliases"


def test_cte_output_is_not_bound_to_a_physical_column():
    schema = analyze_postgres("CREATE TABLE public.t (id int, email text)", "schema.sql")
    query = analyze_postgres(
        "WITH c AS (SELECT email FROM public.t) SELECT id FROM c", "query.sql"
    )
    linked = link_adapters([schema, query])
    assert [e.target_id for e in linked.edges if e.relationship == "references"] == [
        "pg://public/t/table"
    ]
    assert linked.boundaries[0].evidence[0].rule_id == "postgres.column_scope"


def test_relative_import_stays_within_package():
    results = [
        analyze_python("def f(): pass", Path("p/b.py")),
        analyze_python("from .b import f\nfrom ..p.b import f", Path("p/a.py")),
        analyze_python("from .b import f", Path("p/__init__.py")),
    ]
    linked = link_adapters(results)
    assert {e.source_id for e in linked.edges if e.target_id == "py://p.b:f"} >= {
        "py://p.a:%3Cmodule%3E",
        "py://p:%3Cmodule%3E",
    }
    assert [d.reference.symbol for d in linked.diagnostics] == ["..p.b.f"]


def test_dialect_quote_and_input_order():
    pg = analyze_postgres(
        'CREATE TABLE billing.accounts ("Key" int, key int);'
        'CREATE VIEW billing.extract AS SELECT "Key" FROM BILLING.accounts;',
        "pg.sql",
    )
    ora = analyze_oracle(
        'CREATE TABLE billing.accounts ("Key" INT, key INT);'
        "\nCREATE SYNONYM billing.short FOR billing.accounts;"
        "\nCREATE SYNONYM billing.second FOR billing.short;",
        "oracle.sql",
    )
    query = analyze_python(
        "def read(cur):\n    cur.execute('SELECT key FROM billing.accounts')", Path("src/q.py")
    )
    expected = link_adapters([query, pg, ora])
    pairs = {(e.source_id, e.target_id) for e in expected.edges if e.relationship == "references"}
    assert pairs == {
        ("py://q:read", "pg://billing/accounts/table"),
        ("py://q:read", "pg://billing/accounts/column/key"),
        ("pg://billing/extract/view", "pg://billing/accounts/table"),
        ("pg://billing/extract/view", "pg://billing/accounts/column/Key"),
        ("oracle://BILLING/SHORT/synonym", "oracle://BILLING/ACCOUNTS/table"),
        ("oracle://BILLING/SECOND/synonym", "oracle://BILLING/SHORT/synonym"),
    }
    assert all(link_adapters(order) == expected for order in permutations([query, pg, ora]))


def test_unqualified_relation_ambiguity_survives_column_lookup():
    pg = analyze_postgres(
        "CREATE TABLE billing.accounts (id integer); CREATE TABLE analytics.accounts (x text);",
        "schema.sql",
    )
    query = analyze_python('cur.execute("SELECT id FROM accounts")', Path("query.py"))
    snapshot = link_adapters([pg, query])
    expected = ("pg://analytics/accounts/table", "pg://billing/accounts/table")
    assert [(d.reason, d.candidates) for d in snapshot.diagnostics] == [
        ("ambiguous", expected),
        ("ambiguous", expected),
    ]
    assert not any(e.relationship == "references" for e in snapshot.edges)


def test_project_scoped_import_collisions_and_external_ambiguity():
    observations = [
        analyze_python("def load(): pass", Path(f"apps/{app}/src/shared/customer.py"))
        for app in ("billing", "analytics")
    ]
    for path in ("apps/billing/src/caller.py", "tools/caller.py"):
        observations.append(analyze_python("from shared.customer import load", Path(path)))
    snapshot = link_adapters(observations)
    owners = {n.id: n.source_file for n in snapshot.nodes}
    imports = [e for e in snapshot.edges if e.relationship == "references"]
    assert [(owners[e.source_id], owners[e.target_id]) for e in imports] == [
        ("apps/billing/src/caller.py", "apps/billing/src/shared/customer.py")
    ]
    assert len(snapshot.diagnostics) == 1
    assert snapshot.diagnostics[0].reason == "ambiguous"
    assert len(snapshot.diagnostics[0].candidates) == 2
