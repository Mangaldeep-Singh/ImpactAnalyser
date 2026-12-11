import json
from pathlib import Path

import pytest
from conftest import git
from typer.testing import CliRunner

from impactanalyser.cli.main import app
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.impact import compare_sources
from impactanalyser.history.index import HistoryIndex
from impactanalyser.history.snapshot import SourceSnapshot
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


def sql_snapshot(schema, *, duplicate=False):
    file = Path("apps/a/src/m.py")
    query = 'def f(cur):\n    cur.execute("SELECT id FROM public.t")'
    results = (analyze_postgres(schema, "schema.sql"), analyze_python(query, file))
    if duplicate:
        results += (analyze_python("def f(): pass", Path("apps/b/src/m.py")),)
    return SourceSnapshot(link_adapters(results), results, (), {"schema.sql": schema})


@pytest.mark.parametrize("duplicate_at_base", [False, True])
def test_surviving_consumer_matches_when_occurrence_count_changes(duplicate_at_base):
    base = sql_snapshot("CREATE TABLE public.t (id text, key int)", duplicate=duplicate_at_base)
    head = sql_snapshot("CREATE TABLE public.t (key int)", duplicate=not duplicate_at_base)
    (finding,), _ = compare_sources(base, head)
    assert finding["target_id"] == "pg://public/t/column/id"
    assert str(finding["consumer_id"]).split("#")[0] == "py://m:f"
    assert finding["certainty"] == "confirmed"


@pytest.mark.parametrize(
    "head",
    [
        "CREATE TABLE PUBLIC.T (ID TEXT)",
        "CREATE TABLE public.replacement (id text);"
        "CREATE VIEW public.t AS SELECT id FROM public.replacement",
    ],
)
def test_equivalent_spelling_or_replacement_relation_does_not_break_query(head):
    findings, _ = compare_sources(
        sql_snapshot("CREATE TABLE public.t (id TEXT)"), sql_snapshot(head)
    )
    assert findings == []


@pytest.mark.parametrize("case", ["drop", "rename", "add", "ambiguous", "oracle", "fixed", "bad"])
def test_source_comparison(repository, tmp_path, case):
    repo, _, _ = repository
    file = repo / "schema.sql"
    table = "CREATE TABLE public.customer (\n id integer,\n email text\n);"
    other = "\nCREATE TABLE archive.customer (email text);" if case == "ambiguous" else ""
    file.write_text(table + other, encoding="utf-8")
    query = repo / "src" / "app" / "customer.py"
    query.parent.mkdir(parents=True)
    relation = "customer" if case == "ambiguous" else "public.customer"
    query.write_text(
        f'def load(cursor):\n    cursor.execute("SELECT email FROM {relation}")\n', encoding="utf-8"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "source base")
    git(repo, "tag", "source-base")
    replacement = {
        "bad": "CREATE TABLE public.customer (",
        "add": table.replace("email text", "email text, nickname text"),
        "rename": table.replace("email text", "contact text"),
        "oracle": table,
    }.get(case, table.replace(",\n email text", ""))
    file.write_text(replacement + other, encoding="utf-8")
    if case == "oracle":
        (repo / "proc.pkb").write_text("BEGIN\nEXECUTE IMMEDIATE sql_text;\nEND;")
    if case == "fixed":
        query.write_text('def load(cursor):\n    cursor.execute("SELECT id FROM public.customer")')
    git(repo, "add", ".")
    git(repo, "commit", "-m", "source head")
    file.write_text("uncommitted and deliberately invalid")
    index = tmp_path / "report.sqlite"
    outcome = CliRunner().invoke(
        app,
        [
            "history",
            "compare",
            "HEAD",
            "--base",
            "source-base",
            "--repo",
            str(repo),
            "--format",
            "json",
            "--index",
            str(index),
        ],
    )
    assert outcome.exit_code == 0, outcome.exception
    payload = json.loads(outcome.stdout)
    assert (
        json.loads(HistoryIndex(index, GitReader(repo)).load_report(payload["report_id"], 0))
        == payload
    )
    if case in {"drop", "rename"}:
        (finding,) = payload["findings"]
        assert (finding["certainty"], finding["target_id"], finding["consumer_id"]) == (
            "confirmed",
            "pg://public/customer/column/email",
            "py://app.customer:load",
        )
        assert [(e["revision"], e["file"], e["line"]) for e in finding["evidence"]] == [
            ("base", "schema.sql", 3),
            ("head", "schema.sql", 1),
            ("base", "src/app/customer.py", 2),
            ("head", "src/app/customer.py", 2),
        ]
        assert "id integer" in finding["evidence"][1]["snippet"]
        assert payload["coverage"] == "complete"
    else:
        assert payload["findings"] == []
    if case == "ambiguous":
        assert any(i["rule_id"] == "link.ambiguous" for i in payload["diagnostics"])
    if case == "oracle":
        assert any(
            i["file"] == "proc.pkb" and i["line"] == 2 and i["certainty"] == "unknown"
            for i in payload["diagnostics"]
        )
    if case == "bad":
        assert payload["coverage"] == "partial"


@pytest.mark.parametrize(
    "head_spec, expected",
    [
        ('{"responses":{"200":{"description":"ok"}},"operationId":"read"}', False),
        ('{"responses":{"404":{"description":"missing"}},"operationId":"read"}', True),
    ],
)
def test_api_comparison_uses_operation_structure(head_spec, expected):
    from pathlib import Path

    from impactanalyser.history.impact import compare_sources
    from impactanalyser.history.snapshot import SourceSnapshot
    from impactanalyser.linking.resolver import link_adapters
    from impactanalyser.scanners.openapi.adapter import analyze_openapi
    from impactanalyser.scanners.python.adapter import analyze_python

    def scan(operation):
        spec = '{"openapi":"3.0.0","paths":{"/customer":{"get":' + operation + "}}}"
        query = 'requests.get("/customer")'
        results = (analyze_openapi(spec, "openapi.json"), analyze_python(query, Path("repo.py")))
        return SourceSnapshot(
            link_adapters(results), results, (), {"openapi.json": spec, "repo.py": query}
        )

    base = scan('{"operationId":"read", "responses":{"200":{"description":"ok"}}}')
    findings, _ = compare_sources(base, scan(head_spec))
    assert bool(findings) == expected
    if expected:
        assert findings[0]["target_id"] == "api://GET:/customer"


def test_openapi_contract_comparison_handles_deep_aliases_and_bounds_cycles():
    from impactanalyser.history.impact import compare_sources
    from impactanalyser.history.snapshot import analyze_snapshot

    declarations = "x-first: &a0 {type: object}\n" + "".join(
        f"x-alias-{index}: &a{index} {{next: *a{index - 1}}}\n" for index in range(1, 1500)
    )

    def scan(prefix, alias, description):
        spec = (
            "openapi: 3.0.3\n" + prefix + "paths:\n  /customer:\n    get:\n"
            f"      responses:\n        '200': {{description: {description}, x-link: *{alias}}}\n"
        )
        return analyze_snapshot({"openapi.yaml": spec, "repo.py": 'requests.get("/customer")'}, [])

    base = scan(declarations, "a1499", "old")
    findings, issues = compare_sources(base, scan(declarations, "a1499", "new"))
    assert findings[0]["target_id"] == "api://GET:/customer"
    assert not any(item.rule_id == "openapi.contract_unavailable" for item in issues)
    circular = scan("x-cycle: &cycle {next: *cycle}\n", "cycle", "new")
    findings, issues = compare_sources(base, circular)
    assert findings == []
    assert any(item.rule_id == "openapi.contract_unavailable" and item.revision == "head"
               for item in issues)
