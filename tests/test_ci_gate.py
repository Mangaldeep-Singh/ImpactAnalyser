import json

from conftest import git
from typer.testing import CliRunner

from impactanalyser.api.service import CompareRequest, ReportService
from impactanalyser.ci import MergePolicy, evaluate_gate, sarif_document
from impactanalyser.cli.main import app
from impactanalyser.governance import SignoffRequest


def test_merge_policy_and_sarif_are_deterministic(repository, tmp_path, monkeypatch):
    repo, _, _ = repository
    (repo / "table.sql").write_text("CREATE TABLE public.invoice (code text, id int);")
    reader = repo / "a folder" / "query.py"
    reader.parent.mkdir()
    reader.write_text('def read(cur):\n    cur.execute("SELECT code FROM public.invoice")\n')
    git(repo, "add", ".")
    git(repo, "commit", "-m", "table and consumer")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "table.sql").write_text("CREATE TABLE public.invoice (id int);")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "drop the consumed column")
    service = ReportService(tmp_path / "reports", tmp_path)
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(service.store_dir))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    report = service.compare(CompareRequest(repo_path=str(repo), base=base)).report
    sarif = sarif_document(report)
    assert sarif == sarif_document(report) and sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    match = next(row for row in run["results"] if row["level"] == "error")
    assert match["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "a%20folder/query.py"}, "region": {"startLine": 2},
    }
    identity = str(report.report_id)
    out = tmp_path / "blocked.sarif"
    runner = CliRunner()
    blocked = runner.invoke(app, ["ci", "gate", identity, "--sarif-output", str(out)])
    assert blocked.exit_code == 1, blocked.output
    assert "confirmed_findings" in json.loads(blocked.output)["blockers"]
    assert json.loads(out.read_text()) == sarif
    allowed = runner.invoke(app, [
        "ci", "gate", identity, "--no-fail-on-confirmed", "--allow-partial-coverage",
    ])
    assert allowed.exit_code == 0, allowed.output
    assert json.loads(allowed.output)["passed"]
    wrong = runner.invoke(app, ["ci", "gate", identity, "--expected-head", base])
    assert wrong.exit_code == 1
    assert "head_sha_mismatch" in json.loads(wrong.output)["blockers"]
    failed = runner.invoke(app, ["ci", "gate", identity, "--expected-head", "invalid"])
    assert failed.exit_code == 2
    assert runner.invoke(app, [
        "ci", "sarif", identity, "--output", str(tmp_path / "report.sarif"),
    ]).exit_code == 0


def test_gate_uses_only_current_audit_and_rejects_previews(repository, tmp_path):
    repo, _, _ = repository
    (repo / "base.py").write_text("def current(): return 1")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "source baseline")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "unknown.py").write_text("def missing(")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "partial coverage")
    service = ReportService(tmp_path / "reports", tmp_path)
    request = CompareRequest(repo_path=str(repo), base=base)
    report = service.compare(request).report
    policy = MergePolicy(allow_partial_coverage=True)
    ledger = service.signoffs(report.report_id)
    assert ledger is not None and ledger.gates
    pending = evaluate_gate(report, policy, ledger)
    assert pending.blockers == ["unapproved_gates"]
    assert evaluate_gate(report, MergePolicy(), ledger).blockers == [
        "partial_coverage", "unapproved_gates",
    ]
    review = SignoffRequest(
        gate_id=ledger.gates[0].gate_id, reviewer="reviewer",
        rationale="Checked all affected consumers", decision="approved",
    )
    signed = service.record_signoff(report.report_id, review)
    assert evaluate_gate(report, policy, signed).passed
    service.record_signoff(
        report.report_id, review.model_copy(update={"decision": "rejected"}),
    )
    rejected = service.signoffs(report.report_id)
    relaxed = MergePolicy(allow_partial_coverage=True, fail_on_unapproved_gates=False)
    assert evaluate_gate(report, relaxed, rejected).blockers == ["rejected_gates"]
    git(repo, "commit", "--allow-empty", "-m", "new head")
    stale = service.signoffs(report.report_id)
    assert evaluate_gate(report, policy, stale).blockers == ["stale_report", "unapproved_gates"]
    preview = service.compare(request.model_copy(update={"working_tree": True})).report
    assert "working_tree_preview" in evaluate_gate(preview, relaxed).blockers
