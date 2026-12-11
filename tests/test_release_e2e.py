"""Cross-surface acceptance scenarios using committed and dirty disposable Git repositories."""

import json
from collections import Counter
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from impactanalyser.api.app import create_app
from impactanalyser.api.service import ReportDetail, ReportService, group_gates
from impactanalyser.cli.main import app
from impactanalyser.history.models import CompareReport
from impactanalyser.migration.planning import plan_migration, verify_migration
from impactanalyser.ui.view_model import summary

_TABLE = "CREATE TABLE public.customer (id int, email text);\n"
_READER = (
    "def helper(value): return value\n"
    "def serve(value): return helper(value)\n"
    'def load(cur): cur.execute("SELECT email FROM public.customer")\n'
)
_ML = 'def choose(df):\n    return df[["risk", "exposure"]]\n'
_DASHBOARD = Path(__file__).parents[1] / "src/impactanalyser/ui/dashboard.py"


def _fixture(repo: Path, case: str) -> tuple[str, bool]:
    initial = {"schema.sql": _TABLE, "app.py": _READER}
    head: dict[str, str] = {}
    if case in {"breaking", "ambiguous", "polyglot"}:
        head["schema.sql"] = _TABLE.replace(", email text", "")
    if case == "additive":
        head["schema.sql"] = _TABLE.replace("email text", "email text, note text")
    if case == "ambiguous":
        other = "CREATE TABLE archive.customer (email text);\n"
        initial["schema.sql"] += other
        head["schema.sql"] += other
        initial["app.py"] = _READER.replace("FROM public.customer", "FROM customer")
        initial["baseline.py"] = "def incomplete("
    if case == "oracle":
        head["proc.pkb"] = "BEGIN\nEXECUTE IMMEDIATE sql_text;\nEND;\n"
    if case == "ml":
        initial.update({
            "training.py": _ML, "serving.py": _ML,
            "model.yaml": "model_name: scoring\nfeatures: [risk, exposure]\n"
            "training_script: training.py\nserving_script: serving.py\n",
        })
        head["training.py"] = _ML.replace('"risk", ', "")
    if case == "polyglot":
        initial.update({
            "Customer.java": (
                'package demo; interface Repo { @Query(value="SELECT email FROM public.customer",'
                ' nativeQuery=true) String find(); } @RequestMapping("/customer") class Customer {'
                ' Repo repo; @GetMapping("/{id}") String read(String id){return repo.find();} }'
            ),
            "openapi.yaml": (
                "openapi: 3.0.3\npaths:\n  /customer/{id}:\n    get:\n      responses: {}\n"
            ),
            "client.ts": "export function customer(id: string) {return fetch(`/customer/${id}`);}",
        })
    for name, content in initial.items():
        (repo / name).write_text(content, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Matrix base")
    base = git(repo, "rev-parse", "HEAD")
    for name, content in head.items():
        (repo / name).write_text(content, encoding="utf-8")
    if head and case != "ml":
        git(repo, "add", ".")
        git(repo, "commit", "-m", "Matrix head")
    return base, case == "ml"


@pytest.mark.parametrize("case", [
    "breaking", "additive", "ambiguous", "oracle", "ml", "polyglot", "no_change",
])
def test_release_workflow_has_exact_cli_api_and_ui_parity(case, repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    base, preview = _fixture(repo, case)
    store = tmp_path / "reports"
    store.mkdir()
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(store))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(app, [
        "history", "compare", "--working-tree" if preview else "HEAD", "--base", base,
        "--repo", str(repo), "--index", str(store / "cli.sqlite"), "--format", "json",
    ])
    assert result.exit_code == 0, result.output
    cli = CompareReport.model_validate_json(result.output)
    application = ReportService(store, tmp_path)
    client = TestClient(create_app(application))
    request = {
        "repo_path": str(repo), "base": base, "working_tree": preview,
        "include_synthesis": True, "include_plan": True, "include_verification": True,
    }
    response = client.post("/v1/compare", json=request)
    assert response.status_code == 201, response.text
    detail = ReportDetail.model_validate_json(response.content)
    report = detail.report
    assert report.model_dump(exclude={"report_id", "created_at"}) == cli.model_dump(
        exclude={"report_id", "created_at"},
    )
    assert detail.gates == group_gates(cli, plan_migration(cli))
    identity = str(report.report_id)
    assert client.get(f"/reports/{identity}").json() == response.json()["report"]
    assert client.get(f"/reports/{cli.report_id}").json() == json.loads(result.output)
    assert detail.synthesis is not None and detail.migration_plan is not None
    assert all(
        claim.finding_id for role in detail.synthesis.specialists for claim in role.claims
    )
    assert report.merge_base_sha == base
    assert report.head_sha == (None if preview else git(repo, "rev-parse", "HEAD"))
    if case == "breaking":
        assert Counter(f.certainty.value for f in report.findings) == {"confirmed": 1}
    elif case == "additive":
        assert not report.findings and len(report.safe_additions) == 1
        observed = CompareReport.model_validate(client.post("/v1/compare", json=request).json()[
            "report"
        ])
        verification = verify_migration(report, detail.migration_plan, observed)
        assert ("post_step.source_contract", "passed") in {
            (check.name, check.status) for check in verification.checks
        }
    elif case == "ambiguous":
        assert not report.findings
        assert any(d.rule_id == "link.ambiguous" for d in report.diagnostics)
        assert any(row.diagnostic and row.diagnostic.file == "baseline.py"
                   for row in detail.gates.baseline)
    elif case == "oracle":
        assert any(d.rule_id == "oracle.dynamic_sql" for d in report.diagnostics)
    elif case == "ml":
        assert [(f.finding_kind, f.certainty.value) for f in report.findings] == [
            ("ml_training_serving_skew", "inferred"),
        ]
    elif case == "polyglot":
        assert {"java", "api", "ts", "py"} <= {
            f.consumer_id.partition("://")[0] for f in report.findings
        }
    else:
        assert not report.files and not report.findings and not report.safe_additions

    assert client.post("/api/v1/repos/profile", json={"repo_path": str(repo)}).status_code == 200
    callers = client.post("/v1/callers", json={"repo_path": str(repo), "symbol": "helper"})
    assert callers.status_code == 200 and callers.json()["direct_calls"]
    namespace = f"/api/v1/reports/{identity}"
    reviews = client.get(f"{namespace}/signoffs").json()
    assert reviews["current"] is (not preview)
    for gate in reviews["gates"]:
        status = client.post(f"{namespace}/signoffs", json={
            "gate_id": gate["gate_id"], "reviewer": "matrix-reviewer", "decision": "approved",
            "rationale": "Reviewed disposable acceptance fixture",
        }).status_code
        assert status == (400 if preview else 201)
    payload = client.get(f"/v1/reports/{identity}").json()
    if case in {"ambiguous", "oracle"}:
        assert payload["verification"]["status"] == "ready"
    for format in ("html", "markdown"):
        exported = client.get(f"{namespace}/export", params={"format": format})
        assert exported.status_code == 200 and identity in exported.text
    out = tmp_path / "result.sarif"
    policy = runner.invoke(app, ["ci", "gate", identity, "--sarif-output", str(out)])
    assert policy.exit_code in {0, 1}, policy.output
    assert json.loads(policy.output)["passed"] == (policy.exit_code == 0)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "2.1.0"

    testing = pytest.importorskip("streamlit.testing.v1")
    dashboard = testing.AppTest.from_file(str(_DASHBOARD), default_timeout=75).run()
    next(widget for widget in dashboard.radio if widget.label == "Workflow").set_value(
        "Load report"
    ).run()
    report_field = next(
        field for field in dashboard.text_input if field.label == "Or enter report ID"
    )
    report_field.set_value(identity)
    next(widget for widget in dashboard.button if widget.label == "Load report").click().run()
    assert not dashboard.exception and not dashboard.error
    active = dashboard.session_state["active_report"]
    assert active.report == report and active.gates == detail.gates
    display = {metric.label: metric.value for metric in dashboard.metric}
    counters = summary(ReportDetail.model_validate_json(json.dumps(payload)))
    assert display["Confirmed impacts"] == str(counters.confirmed)
    assert display["Inferred impacts"] == str(counters.inferred)
    assert display["Changed-scope unknowns"] == str(counters.changed_scope_unknowns)
    assert display["Baseline diagnostics"] == str(counters.baseline_diagnostics)
