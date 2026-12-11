"""Build reviewable rollout plans from static comparison reports."""

from enum import StrEnum
from hashlib import sha256
from typing import Literal
from uuid import UUID

from impactanalyser.agents import Synthesis, validate_synthesis
from impactanalyser.core.models import Certainty
from impactanalyser.governance import SignoffLedger, in_scope_gate, scope_paths
from impactanalyser.history.models import CompareReport, HistoryRecord, ImpactFinding


class Phase(StrEnum):
    EXPAND = "expand"
    BACKFILL = "backfill"
    VALIDATE = "validate"
    SWITCH = "switch"
    OBSERVE = "observe"
    CONTRACT = "contract"


class Step(HistoryRecord):
    phase: Phase
    action: str
    rollback_trigger: str
    checks: tuple[str, ...]


class Gate(HistoryRecord):
    reason: str
    evidence_id: str | None = None


class MigrationPlan(HistoryRecord):
    schema_version: Literal["1.0"] = "1.0"
    report_id: UUID
    report_digest: str
    strategy: Literal["additive", "phased", "review"]
    targets: tuple[str, ...]
    consumers: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    advisory_finding_ids: tuple[str, ...] = ()
    manual_gates: tuple[Gate, ...]
    steps: tuple[Step, ...]


class Check(HistoryRecord):
    name: str
    status: Literal["passed", "failed", "manual", "pending"]
    detail: str
    evidence_id: str | None = None


class VerificationReport(HistoryRecord):
    schema_version: Literal["1.0"] = "1.0"
    report_id: UUID
    status: Literal["passed", "failed", "manual_review", "pending", "ready"]
    checks: tuple[Check, ...]


_PHASES = (
    Step(
        phase=Phase.EXPAND,
        action="Introduce a compatible schema or interface beside the existing contract.",
        rollback_trigger="Stop expansion on incompatible DDL, excessive locking or failed reads.",
        checks=("Confirm old and new contracts coexist and existing consumer reads still pass.",),
    ),
    Step(
        phase=Phase.BACKFILL,
        action="Backfill in restartable batches and reconcile writes made during the rollout.",
        rollback_trigger="Pause the backfill if reconciliation, throughput or lag exceeds limits.",
        checks=("Reconcile counts, values, errors and replication lag.",),
    ),
    Step(
        phase=Phase.VALIDATE,
        action="Validate schema assertions and test every cited consumer against the new contract.",
        rollback_trigger="Keep consumers on the original contract if validation fails.",
        checks=("Verify compatibility, nullability, uniqueness and consumer readiness.",),
    ),
    Step(
        phase=Phase.SWITCH,
        action="Switch consumers incrementally while retaining the old read and write path.",
        rollback_trigger="Restore the prior routing on increased errors, lag or data divergence.",
        checks=("Confirm readiness and compare old and new reads during the switch.",),
    ),
    Step(
        phase=Phase.OBSERVE,
        action="Observe agreed health metrics through a defined compatibility window.",
        rollback_trigger="Restore the prior routing if health or reconciliation checks regress.",
        checks=("Confirm error rate, latency and data reconciliation meet agreed thresholds.",),
    ),
    Step(
        phase=Phase.CONTRACT,
        action="Retire the old contract after consumer readiness and manual release approval.",
        rollback_trigger="Halt destructive changes if any legacy use or recovery gap remains.",
        checks=("Confirm no legacy reads and verify the approved backup and restore procedure.",),
    ),
)

_ML_PHASES = (
    Step(
        phase=Phase.BACKFILL,
        action="Backfill versioned feature values and preserve snapshots for existing models.",
        rollback_trigger="Pause the feature backfill on freshness or parity failures.",
        checks=("Check point-in-time joins, feature counts and offline/online coverage.",),
    ),
    Step(
        phase=Phase.VALIDATE,
        action="Retrain and re-evaluate candidates and validate the serving feature contract.",
        rollback_trigger="Keep the active model if validation, evaluation or serving parity fails.",
        checks=(
            "Compare training and serving column order, types, defaults and transforms.",
            "Review offline evaluation, calibration and approved acceptance thresholds.",
        ),
    ),
    Step(
        phase=Phase.SWITCH,
        action="Canary the versioned feature set and model behind the existing serving contract.",
        rollback_trigger="Restore serving to the previous model and feature version on regression.",
        checks=("Compare prediction distributions, freshness and serving error rates.",),
    ),
)


def _ml_finding(finding: ImpactFinding) -> bool:
    return (
        finding.finding_kind == "ml_training_serving_skew"
        or finding.target_id.startswith("ml://")
        or finding.consumer_id.startswith("ml://")
        or any(
            item.adapter in {"notebook", "dbt", "ml_config", "feature_store"}
            or item.rule_id.startswith("ml.")
            for item in finding.evidence
        )
    )


def _ml_steps() -> tuple[Step, ...]:
    by_phase = {step.phase: step for step in _ML_PHASES}
    return tuple(
        Step(
            phase=base.phase,
            action=f"{base.action} {extra.action}",
            rollback_trigger=f"{base.rollback_trigger} {extra.rollback_trigger}",
            checks=base.checks + extra.checks,
        )
        if (extra := by_phase.get(base.phase))
        else base
        for base in _PHASES
    )


def _additive_proof(report: CompareReport) -> bool:
    changed_paths = {delta.new_path for delta in report.files}
    proof_locations = {(proof.file, proof.line) for proof in report.safe_additions}
    if (
        report.findings
        or not report.files
        or not report.safe_additions
        or any(delta.kind not in {"A", "M"} or not delta.new_path for delta in report.files)
        or {proof.file for proof in report.safe_additions} != changed_paths
        or any(
            diagnostic.revision != "base"
            and diagnostic.file in changed_paths
            and not (
                diagnostic.rule_id == "link.unresolved"
                and diagnostic.source_rule_id == "migration.target"
                and (diagnostic.file, diagnostic.line) in proof_locations
            )
            for diagnostic in report.diagnostics
        )
    ):
        return False
    return all(
        proof.revision == "head"
        and proof.rule_id == "schema.append_nullable_column"
        and proof.certainty == Certainty.CONFIRMED
        and proof.adapter in {"postgres", "oracle"}
        and proof.file in changed_paths
        for proof in report.safe_additions
    )


def plan_migration(report: CompareReport, synthesis: Synthesis | None = None) -> MigrationPlan:
    advisory: tuple[str, ...] = ()
    if synthesis is not None:
        validate_synthesis(report, synthesis)
        advisory = tuple(
            sorted(
                {
                    claim.finding_id
                    for specialist in synthesis.specialists
                    for claim in specialist.claims
                    if claim.finding_id.startswith("/findings/")
                }
            )
        )
    return _plan(report, advisory)


def _plan(report: CompareReport, advisory: tuple[str, ...]) -> MigrationPlan:
    gates = [
        Gate(
            reason=f"Resolve {diagnostic.rule_id} before advancing.",
            evidence_id=f"/diagnostics/{i}",
        )
        for i, diagnostic in enumerate(report.diagnostics)
    ]
    for i, finding in enumerate(report.findings):
        evidence_id = f"/findings/{i}"
        if finding.finding_kind.startswith("behavioral_"):
            gates.append(
                Gate(
                    reason="Review changed behavior with the affected consumer owner.",
                    evidence_id=evidence_id,
                )
            )
        elif finding.certainty != Certainty.CONFIRMED:
            gates.append(
                Gate(
                    reason="Review the uncertainty in this dependency.",
                    evidence_id=evidence_id,
                )
            )
    has_ml = any(_ml_finding(finding) for finding in report.findings)
    if report.coverage == "partial":
        gates.append(Gate(reason="Complete the missing analysis or obtain manual risk acceptance."))
    strategy: Literal["additive", "phased", "review"]
    steps: tuple[Step, ...]
    if has_ml:
        strategy, steps = "phased", _ml_steps()
    elif any(not finding.finding_kind.startswith("behavioral_") for finding in report.findings):
        strategy, steps = "phased", _PHASES
    elif report.findings:
        strategy, steps = "review", ()
    elif _additive_proof(report):
        strategy, steps = "additive", (_PHASES[0], _PHASES[2])
    else:
        strategy, steps = "review", ()
        gates.append(Gate(reason="Establish the change class before selecting a rollout path."))
    evidence_ids = (
        tuple(f"/safe_additions/{i}" for i in range(len(report.safe_additions)))
        if strategy == "additive"
        else tuple(f"/findings/{i}" for i in range(len(report.findings)))
    )
    return MigrationPlan(
        report_id=report.report_id,
        report_digest=_report_digest(report),
        strategy=strategy,
        targets=tuple(sorted({finding.target_id for finding in report.findings})),
        consumers=tuple(sorted({finding.consumer_id for finding in report.findings})),
        evidence_ids=evidence_ids,
        advisory_finding_ids=advisory,
        manual_gates=tuple(gates),
        steps=steps,
    )


def _report_digest(report: CompareReport) -> str:
    if all(f.finding_kind == "schema_change" and f.writer is None for f in report.findings):
        payload = report.model_dump_json(
            exclude={"findings": {"__all__": {"finding_kind", "writer"}}}
        )
    else:
        payload = report.model_dump_json()
    return sha256(payload.encode()).hexdigest()


def verify_migration(
    report: CompareReport, plan: MigrationPlan, observed: CompareReport | None = None,
    *, ledger: SignoffLedger | None = None,
) -> VerificationReport:
    """Check plan integrity and optional post-change comparator evidence."""
    valid_refs = {f"/findings/{i}" for i in range(len(report.findings))}
    valid = set(plan.advisory_finding_ids) <= valid_refs and plan == _plan(
        report, tuple(sorted(set(plan.advisory_finding_ids)))
    )
    checks: list[Check] = [
        Check(
            name="preflight.plan_contract",
            status="passed" if valid else "failed",
            detail="Verify the plan, phases and review gates against the input report.",
        )
    ]
    if valid and ledger is not None:
        return _verify_release(report, plan, checks, ledger, observed)
    if valid:
        checks.extend(
            Check(
                name="preflight.ml_lifecycle",
                status="manual",
                detail="Validate feature backfill, model evaluation and serving parity in staging.",
                evidence_id=f"/findings/{index}",
            )
            for index, finding in enumerate(report.findings)
            if _ml_finding(finding)
        )
        checks.extend(
            Check(
                name="preflight.manual_review",
                status="manual",
                detail=gate.reason,
                evidence_id=gate.evidence_id,
            )
            for gate in plan.manual_gates
        )
        structural = _observe(report, plan, observed)
        checks.append(structural)
        if structural.status == "passed":
            checks.append(
                Check(
                    name="post_step.consumer_readiness",
                    status="manual",
                    detail="Validate consumer readiness and rollout observations manually.",
                )
            )
    statuses = {check.status for check in checks}
    status: Literal["passed", "failed", "manual_review", "pending"]
    if "failed" in statuses:
        status = "failed"
    elif "manual" in statuses:
        status = "manual_review"
    elif "pending" in statuses:
        status = "pending"
    else:
        status = "passed"
    return VerificationReport(report_id=report.report_id, status=status, checks=tuple(checks))


def _verify_release(
    report: CompareReport, plan: MigrationPlan, checks: list[Check],
    ledger: SignoffLedger, observed: CompareReport | None,
) -> VerificationReport:
    current = (
        ledger.current and ledger.report_id == report.report_id and report.head_sha is not None
    )
    checks.append(Check(
        name="preflight.revision_pair",
        status="passed" if current else "manual",
        detail="Reconfirm the base and target refs before release sign-off.",
    ))
    if any(
        diagnostic.file is None or diagnostic.rule_id == "snapshot.language_scope"
        for diagnostic in report.diagnostics
    ):
        checks.append(Check(
            name="preflight.analysis_scope", status="manual",
            detail="Resolve repository-wide analysis gaps before release.",
        ))
    if any(finding.certainty == Certainty.CONFIRMED for finding in report.findings):
        checks.append(Check(
            name="preflight.confirmed_impacts", status="manual",
            detail="Resolve the remaining confirmed findings before release.",
        ))
    latest = {
        entry.gate_id: entry.decision for entry in ledger.audit
        if entry.report_id == report.report_id
        and (entry.repository_id, entry.merge_base_sha, entry.head_sha)
        == (report.repository_id, report.merge_base_sha, report.head_sha)
    }
    paths = scope_paths(report)
    for gate in plan.manual_gates:
        if not in_scope_gate(report, gate.evidence_id, paths):
            continue
        decision = latest.get(gate.evidence_id or "", "pending") if current else "stale"
        status: Literal["passed", "failed", "manual"] = "manual"
        if decision in {"approved", "rejected"}:
            status = "passed" if decision == "approved" else "failed"
        checks.append(Check(
            name="preflight.manual_review", status=status,
            detail=f"Manual gate is {decision}.", evidence_id=gate.evidence_id,
        ))
    if observed is not None:
        checks.append(_observe(report, plan, observed))
    result: Literal["ready", "failed", "manual_review"]
    if any(check.status == "failed" for check in checks):
        result = "failed"
    elif any(check.status in {"manual", "pending"} for check in checks):
        result = "manual_review"
    else:
        result = "ready"
    return VerificationReport(report_id=report.report_id, status=result, checks=tuple(checks))


def _observe(report: CompareReport, plan: MigrationPlan, observed: CompareReport | None) -> Check:
    name = "post_step.source_contract"
    if observed is None:
        return Check(name=name, status="pending", detail="Supply a post-change comparison report.")
    if (
        observed.repository_id != report.repository_id
        or observed.merge_base_sha != report.merge_base_sha
    ):
        return Check(name=name, status="failed", detail="Observed report has unrelated provenance.")
    if any(
        finding.finding_kind != "ml_training_serving_skew"
        and not finding.finding_kind.startswith("behavioral_")
        for finding in observed.findings
    ):
        return Check(
            name=name, status="failed", detail="Observed source still has impact findings."
        )
    if observed.findings:
        return Check(name=name, status="manual", detail="Review observed behavioral findings.")
    if observed.coverage != "complete" or observed.diagnostics:
        return Check(
            name=name, status="manual", detail="Observed coverage leaves unresolved evidence."
        )
    if observed.report_id == report.report_id:
        return Check(name=name, status="pending", detail="Supply a fresh comparison report.")
    if (
        plan.strategy == "additive"
        and _additive_proof(observed)
        and observed.head_sha == report.head_sha
        and observed.safe_additions == report.safe_additions
        and observed.files == report.files
    ):
        return Check(
            name=name,
            status="passed",
            detail="Fresh source comparison confirms the planned additive contract.",
        )
    return Check(
        name=name,
        status="manual",
        detail="Review schema assertions and consumer readiness before rollout.",
    )
