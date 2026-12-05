import json
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from typer.testing import CliRunner

from impactanalyser.agents import synthesize
from impactanalyser.cli.main import app
from impactanalyser.core.models import Certainty
from impactanalyser.history.models import (
    CompareReport,
    Diagnostic,
    FileDelta,
    ImpactFinding,
    SourceFindingEvidence,
)
from impactanalyser.migration import plan_migration, verify_migration


def make_report(*, breaking=False, additive=False, unknown=False):
    evidence = SourceFindingEvidence(
        revision="head",
        file="schema.sql",
        line=1,
        snippet="optional_column text",
        rule_id="schema.append_nullable_column",
        adapter="postgres",
        certainty=Certainty.CONFIRMED,
    )
    return CompareReport(
        requested_base="base",
        requested_head="head",
        branch=None,
        base_tip_sha="a" * 40,
        merge_base_sha="a" * 40,
        head_sha="b" * 40,
        report_id=UUID(int=2),
        repository_id="fixture",
        created_at=datetime.now(UTC),
        coverage="partial" if unknown else "complete",
        findings=[
            ImpactFinding(
                target_id="pg://public/t/column/email",
                consumer_id="py://app:read",
                rule_id="PG_REMOVED_COLUMN_READ",
                certainty=Certainty.CONFIRMED,
                confidence=1,
                evidence=[evidence.model_copy(update={"revision": "base"}), evidence],
            )
        ]
        if breaking
        else [],
        diagnostics=[Diagnostic(rule_id="oracle.dynamic_sql", reason="Target ambiguous")]
        if unknown
        else [],
        safe_additions=[evidence] if additive else [],
        files=[
            FileDelta(
                parent="a" * 40,
                child="b" * 40,
                kind="M",
                old_path="schema.sql",
                new_path="schema.sql",
                old_blob="c" * 40,
                new_blob="d" * 40,
            )
        ],
    )


def test_breaking_plan_phases_and_advisory_synthesis():
    report = make_report(breaking=True)
    plan = plan_migration(report, synthesize(report))
    assert plan.strategy == "phased"
    assert [step.phase for step in plan.steps] == [
        "expand",
        "backfill",
        "validate",
        "switch",
        "observe",
        "contract",
    ]
    assert all(step.rollback_trigger and step.checks for step in plan.steps)
    assert plan.consumers == ("py://app:read",)
    assert plan.advisory_finding_ids == ("/findings/0",)
    assert verify_migration(report, plan).status == "pending"
    assert verify_migration(report, plan, report).status == "failed"


def test_legacy_plan_digest_and_behavioral_only_review():
    report = make_report(breaking=True)
    v1 = report.model_dump_json(exclude={"findings": {"__all__": {"finding_kind", "writer"}}})
    legacy_plan = plan_migration(CompareReport.model_validate_json(v1))
    assert legacy_plan.report_digest == sha256(v1.encode()).hexdigest()
    assert verify_migration(report, legacy_plan).status == "pending"

    finding = report.findings[0].model_copy(
        update={
            "finding_kind": "behavioral_body_change",
            "certainty": Certainty.INFERRED,
        }
    )
    behavioral = report.model_copy(update={"findings": [finding]})
    plan = plan_migration(behavioral)
    assert plan.strategy == "review"
    assert not plan.steps
    assert plan.manual_gates[0].evidence_id == "/findings/0"
    assert verify_migration(behavioral, plan).status == "manual_review"


def test_additive_fast_path_needs_positive_complete_proof():
    report = make_report(additive=True)
    plan = plan_migration(report)
    assert plan.strategy == "additive"
    assert [step.phase for step in plan.steps] == ["expand", "validate"]
    assert verify_migration(report, plan, report).status == "pending"
    fresh = report.model_copy(update={"report_id": UUID(int=8)})
    checked = verify_migration(report, plan, fresh)
    assert checked.status == "manual_review"
    assert checked.checks[-2].status == "passed"
    assert plan_migration(make_report()).strategy == "review"
    assert plan_migration(report.model_copy(update={"files": []})).strategy == "review"


def test_unknown_boundary_and_provenance_gates():
    report = make_report(unknown=True, additive=True)
    report = report.model_copy(
        update={
            "diagnostics": [
                Diagnostic(
                    rule_id="oracle.dynamic_sql", reason="Target ambiguous", file="schema.sql"
                )
            ]
        }
    )
    plan = plan_migration(report)
    assert plan.strategy == "review"
    assert any(gate.evidence_id == "/diagnostics/0" for gate in plan.manual_gates)
    assert verify_migration(report, plan, report).status == "manual_review"
    unrelated = report.model_copy(update={"merge_base_sha": "f" * 40})
    assert verify_migration(report, plan, unrelated).status == "failed"
    tampered = plan.model_copy(update={"manual_gates": ()})
    assert verify_migration(report, tampered).status == "failed"


def test_added_migration_with_safe_proof_retains_unrelated_manual_gates():
    report = make_report(additive=True, unknown=True)
    report = report.model_copy(
        update={
            "files": [report.files[0].model_copy(update={"kind": "A", "old_path": None})],
            "diagnostics": [
                Diagnostic(rule_id="link.ambiguous", reason="Target ambiguous", file="query.sql"),
                Diagnostic(
                    rule_id="link.unresolved",
                    source_rule_id="migration.target",
                    reason="Unresolved migration reference",
                    revision="head",
                    file="schema.sql",
                    line=1,
                ),
            ],
        }
    )
    plan = plan_migration(report, synthesize(report))
    assert plan.strategy == "additive"
    assert plan.advisory_finding_ids == ()
    assert {gate.evidence_id for gate in plan.manual_gates} >= {"/diagnostics/0", "/diagnostics/1"}
    assert verify_migration(report, plan).status == "manual_review"
    assert {check.evidence_id for check in verify_migration(report, plan).checks} >= {
        "/diagnostics/0",
        "/diagnostics/1",
    }
    unrelated = report.diagnostics[-1].model_copy(update={"source_rule_id": "link.literal_select"})
    assert plan_migration(report.model_copy(update={"diagnostics": [unrelated]})).strategy == (
        "review"
    )
    extra = report.files[0].model_copy(update={"new_path": "another.sql"})
    assert plan_migration(report.model_copy(update={"files": [*report.files, extra]})).strategy == (
        "review"
    )
    ambiguous = report.diagnostics[-1].model_copy(update={"rule_id": "link.ambiguous"})
    assert plan_migration(report.model_copy(update={"diagnostics": [ambiguous]})).strategy == (
        "review"
    )


def test_partial_observation_with_surviving_break_fails_verification():
    report = make_report(breaking=True)
    observed = make_report(breaking=True, unknown=True).model_copy(
        update={"report_id": UUID(int=8)}
    )
    assert verify_migration(report, plan_migration(report), observed).status == "failed"


def test_cli_summarize_plan_verify_formats_and_exit_codes(tmp_path):
    report_file = tmp_path / "impact.json"
    advisory_file = tmp_path / "summary.json"
    plan_file = tmp_path / "plan.json"
    report_file.write_text(make_report(additive=True).model_dump_json(), encoding="utf-8")
    runner = CliRunner()
    summary = runner.invoke(app, ["agents", "summarize", str(report_file), "--format", "json"])
    assert summary.exit_code == 0
    assert len(json.loads(summary.stdout)["specialists"]) == 3
    advisory_file.write_text(summary.stdout, encoding="utf-8")
    summarized_text = runner.invoke(app, ["agents", "summarize", str(report_file)])
    assert summarized_text.exit_code == 0 and summarized_text.stdout.strip()
    report_file.write_text(make_report(unknown=True).model_dump_json(), encoding="utf-8")
    partial = runner.invoke(app, ["agents", "summarize", str(report_file)])
    assert "Coverage: partial. Diagnostics: 1" in partial.stdout
    report_file.write_text(make_report(additive=True).model_dump_json(), encoding="utf-8")
    plan = runner.invoke(
        app,
        [
            "migration",
            "plan",
            str(report_file),
            "--synthesis",
            str(advisory_file),
            "--format",
            "json",
        ],
    )
    assert plan.exit_code == 0
    assert json.loads(plan.stdout)["strategy"] == "additive"
    plan_file.write_text(plan.stdout, encoding="utf-8")
    plan_text = runner.invoke(app, ["migration", "plan", str(report_file)])
    assert plan_text.exit_code == 0 and "Rollback trigger" in plan_text.stdout
    unrelated = dict(json.loads(summary.stdout), report_id=str(UUID(int=3)))
    advisory_file.write_text(json.dumps(unrelated), encoding="utf-8")
    assert (
        runner.invoke(
            app, ["migration", "plan", str(report_file), "--synthesis", str(advisory_file)]
        ).exit_code
        == 1
    )
    args = ["migration", "verify", str(report_file), str(plan_file), "--observed", str(report_file)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert "Verification: pending" in result.stdout
    tampered = dict(json.loads(plan.stdout), steps=[])
    plan_file.write_text(json.dumps(tampered), encoding="utf-8")
    result = runner.invoke(app, [*args, "--format", "json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "failed"
    assert runner.invoke(app, ["migration", "plan", str(plan_file)]).exit_code == 1
    assert (
        runner.invoke(app, ["migration", "plan", str(report_file), "--format", "csv"]).exit_code
        == 2
    )
