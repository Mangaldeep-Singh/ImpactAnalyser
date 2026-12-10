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
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.sql.postgres import analyze_postgres


def test_ts_calls_and_signature_break(repository, tmp_path):
    repo, _, _ = repository
    (repo / "service.ts").write_text(
        "export function assess(id: string) { return id; }\n",
        encoding="utf-8",
    )
    (repo / "client.ts").write_text(
        "import { assess as check } from './service';\n"
        "export function submit() { return check('merchant'); }\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base TypeScript fixture")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "service.ts").write_text(
        "export function assess(id: string, strict: boolean) { return id; }\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "narrow TypeScript signature")

    runner = CliRunner()
    response = runner.invoke(app, ["callers", "assess", "--repo", str(repo), "--format", "json"])
    assert response.exit_code == 0, response.output
    report = json.loads(response.output)
    assert report["target_canonical_id"] == "ts://service:assess"
    assert report["direct_calls"][0]["source_id"] == "ts://client:submit"
    api = TestClient(create_app(ReportService(tmp_path / "reports", tmp_path)))
    reply = api.post("/v1/callers", json={"repo_path": str(repo), "symbol": "assess"})
    assert reply.status_code == 200
    assert reply.json() == report
    response = runner.invoke(
        app,
        [
            "history",
            "compare",
            "HEAD",
            "--base",
            base,
            "--repo",
            str(repo),
            "--format",
            "json",
        ],
    )
    assert response.exit_code == 0, response.output
    findings = json.loads(response.output)["findings"]
    assert [(row["consumer_id"], row["certainty"]) for row in findings] == [
        ("ts://client:submit", "confirmed"),
    ]


@pytest.mark.parametrize(
    ("previous", "current", "arguments", "expected"),
    [
        ("id: string", "id: string, strict = false", "'merchant'", None),
        ("id: string", "id: string, strict: boolean", "...ids", "inferred"),
        ("id: string, extra: string", "id: string", "'id', 'extra'", "confirmed"),
        ("q: { id: string }", "q: { key: string }", "{ id: 'm' }", "confirmed"),
    ],
)
def test_typescript_signature_witness(repository, previous, current, arguments, expected):
    repo, _, _ = repository
    source = f"\nexport function submit() {{ return assess({arguments}); }}\n"
    for name, signature in (("old", previous), ("new", current)):
        (repo / "service.ts").write_text(
            f"export function assess({signature}) {{ return 1; }}{source}", encoding="utf-8"
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", name)
    response = CliRunner().invoke(
        app,
        ["history", "compare", "HEAD", "--base", "HEAD~1", "--repo", str(repo), "--format", "json"],
    )
    assert response.exit_code == 0, response.output
    findings = json.loads(response.output)["findings"]
    assert [row["certainty"] for row in findings] == ([expected] if expected else [])


def test_commonjs_and_class_calls_link_to_source_lines():
    adapter = analyze_ecmascript(
        "class Service {\n  check() { return this.validate(); }\n  validate() { return 1; }\n}\n"
        "module.exports = { Service };\n",
        "service.cjs",
    )
    client = analyze_ecmascript(
        "const { Service } = require('./service.cjs');\n"
        "function handle() { return new Service(); }\n",
        "client.cjs",
    )
    snapshot = link_adapters([adapter, client])
    assert {
        (edge.source_id, edge.target_id, edge.evidence[0].line)
        for edge in snapshot.edges
        if edge.relationship == "calls"
    } == {
        ("js://service:Service.check", "js://service:Service.validate", 2),
        ("js://client:handle", "js://service:Service", 2),
    }


def test_typescript_links_static_http_typeorm_and_sql_and_reports_unknowns():
    adapter = analyze_ecmascript(
        "import axios from 'axios';\n"
        "import { Entity, Column } from 'typeorm';\n"
        "@Entity({ schema: 'billing', name: 'invoices' })\n"
        "class Invoice { @Column({ name: 'status' }) status!: string; }\n"
        "const UPDATE = `UPDATE billing.invoices SET status = 'ARCHIVED'`;\n"
        "export async function archive(id: string, url: string, key: string) {\n"
        "  const response = await axios.get(`/invoices/${id}`);\n"
        "  const record = response.data;\n"
        "  pool.query(UPDATE);\n"
        "  prisma.$queryRaw`SELECT status FROM billing.invoices`;\n"
        "  prisma.invoice.findMany();\n"
        "  pool.query(key); fetch(url); eval(key); return record[key] || record.status;\n"
        "}\n",
        "invoice.ts",
    )
    openapi = analyze_openapi(
        """openapi: 3.1.0
paths:
  /invoices/{id}:
    get:
      responses:
        '200':
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Invoice'
components:
  schemas:
    Invoice:
      type: object
      properties:
        status:
          type: string
""",
        "invoice.yaml",
    )
    sql = analyze_postgres("CREATE TABLE billing.invoices (status text);", "invoice.sql")
    linked = link_adapters([adapter, openapi, sql])
    targets = {(edge.source_id, edge.target_id) for edge in linked.edges}
    assert ("ts://invoice:archive", "api://GET:/invoices/{id}") in targets
    assert any(
        source == "ts://invoice:archive"
        and target.endswith("/status")
        and target.startswith("api://")
        for source, target in targets
    )
    assert ("ts://invoice:Invoice", "pg://billing/invoices/column/status") in targets
    assert ("ts://invoice:archive", "pg://billing/invoices/column/status") in targets
    assert any(
        reference.symbol == "SELECT status FROM billing.invoices"
        for reference in adapter.references
    )
    assert {boundary.evidence[0].rule_id for boundary in adapter.boundaries} >= {
        "ecma.dynamic_sql",
        "ecma.dynamic_url",
        "ecma.dynamic_call",
        "ecma.dynamic_property",
        "ecma.prisma_mapping",
    }
