import json

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportService
from impactanalyser.cli.main import app
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.ecmascript import analyze_ecmascript
from impactanalyser.scanners.java import analyze_java
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.sql.postgres import analyze_postgres


@pytest.mark.parametrize("head_parameters", ["String id, boolean strict", "int id", ""])
def test_java_signature_and_caller_contract(repository, tmp_path, head_parameters):
    repo, _, _ = repository
    (repo / "Risk.java").write_text(
        'package demo; class Risk { String assess(String id) { return ""; } }',
        encoding="utf-8",
    )
    (repo / "Report.java").write_text(
        "package demo; class Report { Risk service; String show() { "
        'return service.assess("merchant"); } }',
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base Java fixture")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "Risk.java").write_text(
        f'package demo; class Risk {{ String assess({head_parameters}) {{ return ""; }} }}',
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "narrow Java signature")

    runner = CliRunner()
    args = ["--repo", str(repo), "--format", "json"]
    response = runner.invoke(app, ["callers", "assess", "--ref", base, *args])
    assert response.exit_code == 0, response.output
    report = json.loads(response.output)
    assert report["target_canonical_id"] == "java://demo.Risk#assess"
    assert report["direct_calls"][0]["source_id"] == "java://demo.Report#show"
    client = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    response = client.post(
        "/v1/callers", json={"repo_path": str(repo), "ref": base, "symbol": "assess"}
    )
    assert response.status_code == 200
    assert response.json() == report
    response = runner.invoke(app, ["history", "compare", "HEAD", "--base", base, *args])
    assert response.exit_code == 0, response.output
    findings = json.loads(response.output)["findings"]
    assert [(row["finding_kind"], row["consumer_id"], row["certainty"]) for row in findings] == [
        ("java_signature_break", "java://demo.Report#show", "confirmed"),
    ]


def test_java_overloads_scope_and_diagnostics():
    source = """package demo;
import java.lang.reflect.Method;
class Risk {
    String choose(int count) { return "count"; }
    String choose(String id) { return id; }
    String run() {
        { String item = "id"; choose(item); }
        { int item = 1; choose(item); }
        return choose(build());
    }
    void reflect(Method method, Object item) throws Exception {
        Class.forName("demo.Risk");
        method.invoke(item);
    }
}"""
    linked = link_adapters([analyze_java(source, "Risk.java")])
    calls = [edge for edge in linked.edges if edge.relationship == "calls"]
    assert [(call.target_id, call.evidence[0].line) for call in calls] == [
        ("java://demo.Risk#choose(int)", 8),
        ("java://demo.Risk#choose(java.lang.String)", 7),
    ]
    ambiguities = [item for item in linked.diagnostics if item.reason == "ambiguous"]
    assert len(ambiguities) == 1
    assert ambiguities[0].reference.evidence[0].line == 9
    assert {
        (record.evidence[0].rule_id, record.evidence[0].line) for record in linked.boundaries
    } == {("java.reflection", 12), ("java.reflection", 13)}


def test_adding_overload_preserves_existing_callers(repository):
    repo, _, _ = repository
    source = (
        'package demo; class Risk { String assess(String id) { return id; } '
        'String show() { return assess("merchant"); } }'
    )
    target = repo / "Risk.java"
    target.write_text(source, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "single Java callable")
    base = git(repo, "rev-parse", "HEAD")
    target.write_text(source[:-1] + 'String assess(int id) { return ""; } }', encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add Java overload")
    response = CliRunner().invoke(
        app, ["history", "compare", "HEAD", "--base", base, "--repo", str(repo), "--format", "json"]
    )
    assert response.exit_code == 0, response.output
    assert json.loads(response.output)["findings"] == []


def test_java_db_and_http_cross_layer_path():
    linked = link_adapters(
        [
            analyze_postgres("CREATE TABLE billing.accounts (risk_code text);", "db/schema.sql"),
            analyze_java(
                """package demo;
@Entity
@Table(schema="billing", name="accounts")
class Account {
    @Column(name="risk_code") String risk;
    @JoinColumn(name="risk_code") String parent;
}
interface Repo {
    @Query(value="SELECT risk_code FROM billing.accounts WHERE risk_code <> ?1", nativeQuery=true)
    String fetch(String id);
    @Query("select a.risk from Account a")
    String jpql();
}
@RequestMapping("/risk")
class RiskController {
    Repo repository;
    JdbcTemplate jdbc;
    static final String UPDATE = "UPDATE billing.accounts SET risk_code = 'NEW'";
    @GetMapping("/{id}")
    String risk(String id) { return repository.fetch(id); }
    void write(String fragment) {
        jdbc.update(UPDATE);
        jdbc.query("SELECT risk_code FROM billing.accounts " + fragment);
    }
}""",
                "service/RiskController.java",
            ),
            analyze_openapi(
                "openapi: 3.0.3\npaths:\n  /risk/{id}:\n    get:\n      responses: {}\n",
                "service/openapi.yaml",
            ),
            analyze_ecmascript(
                "export function client(id: string) { return fetch(`/risk/${id}`); }",
                "portal/client.ts",
            ),
        ]
    )
    source = "java://demo.RiskController#risk"
    repository = "java://demo.Repo#fetch"
    column = "pg://billing/accounts/column/risk_code"
    endpoints = [node for node in linked.nodes if node.node_type == "operation"]
    provider = next(node for node in endpoints if node.metadata.get("java_provider"))
    spec = next(node for node in endpoints if node.evidence[0].adapter == "openapi")
    edges = {(edge.source_id, edge.target_id): edge for edge in linked.edges}
    assert ("ts://portal.client:client", spec.id) in edges
    assert (spec.id, provider.id) in edges
    assert (provider.id, source) in edges
    assert edges[(source, repository)].certainty.value == "inferred"
    assert edges[(repository, column)].evidence[0].line == 9
    assert ("java://demo.Account", column) in edges
    write = edges[("java://demo.RiskController#write", column)]
    assert write.metadata["access"] == "write"
    assert write.evidence[0].line == 22
    assert {(b.evidence[0].rule_id, b.evidence[0].line) for b in linked.boundaries} == {
        ("java.jpql", 11),
        ("java.dynamic_sql", 23),
    }


def test_java_live_dispatch_requires_compatible_call_and_caps_uncertain_conversion():
    result = link_adapters([analyze_java(
        'class R { void exact(int x) {} void maybe(CharSequence x) {} '
        'void use() { exact("a"); maybe("a"); } }', "R.java",
    )])
    assert [(edge.target_id, edge.certainty.value) for edge in result.edges
            if edge.relationship == "calls"] == [("java://R#maybe", "inferred")]
    assert any(d.reason == "incompatible_call" and d.candidates == ("java://R#exact",)
               for d in result.diagnostics)


@pytest.mark.parametrize(("head_type", "breaks"), [("long", False), ("boolean", True)])
def test_java_compare_prefers_viable_head_over_removed_overload(repository, head_type, breaks):
    repo, _, _ = repository
    path = repo / "R.java"
    code = 'class R { void f(TYPE x) {} void f(String s) {} void g() { f(1); } }'
    for parameter in ("int", head_type):
        path.write_text(code.replace("TYPE", parameter), encoding="utf-8")
        git(repo, "add", "R.java")
        git(repo, "commit", "-m", f"Overload {parameter}")
    run = CliRunner().invoke(
        app, ["history", "compare", "HEAD", "--base", "HEAD^", "--repo", str(repo),
              "--format", "json"],
    )
    assert run.exit_code == 0, run.output
    findings = json.loads(run.output)["findings"]
    assert [(finding["finding_kind"], finding["certainty"]) for finding in findings] == (
        [("call_graph", "confirmed")] if breaks else []
    )


def test_java_final_local_sql_literals_respect_shadowing():
    java = analyze_java(
        'import java.sql.Statement; class R { final String sql = "SELECT a FROM billing.t";'
        ' void use(Statement s, String sql) { s.executeQuery(sql);'
        ' { final String sql2 = "SELECT b FROM billing.t"; s.executeQuery(sql2); }'
        ' s.executeQuery(this.sql); } }', "R.java",
    )
    statements = [ref.symbol for ref in java.references if ref.expected_types == ["sql_statement"]]
    assert sorted(statements) == [
        "SELECT a FROM billing.t", "SELECT b FROM billing.t",
    ]
    assert [b.evidence[0].rule_id for b in java.boundaries] == ["java.dynamic_sql"]
