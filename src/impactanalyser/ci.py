"""Deterministic PR policy and SARIF 2.1.0 annotations."""

import re
from collections import Counter
from hashlib import sha256
from urllib.parse import quote
from uuid import UUID

from pydantic import Field

from impactanalyser import __version__
from impactanalyser.governance import SignoffLedger, in_scope_gate, scope_paths
from impactanalyser.history.git_reader import HistoryError
from impactanalyser.history.models import CompareReport, HistoryRecord
from impactanalyser.history.working_tree import source_path
from impactanalyser.migration.planning import plan_migration

_SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_SEVERITY = {"confirmed": "error", "inferred": "warning", "unknown": "note"}
_CELL = re.compile(r"(.+\.ipynb)#cell-([1-9][0-9]{0,7})\Z", re.IGNORECASE)


class MergePolicy(HistoryRecord):
    fail_on_confirmed: bool = True
    fail_on_inferred: bool = False
    fail_on_unapproved_gates: bool = True
    allow_partial_coverage: bool = False
    expected_head: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class MergeDecision(HistoryRecord):
    schema_version: str = "1.0"
    report_id: UUID
    repository_id: str
    merge_base_sha: str
    head_sha: str | None
    passed: bool
    blockers: list[str]
    counts: dict[str, int]
    unapproved_gates: list[str]
    policy: MergePolicy


def evaluate_gate(
    report: CompareReport, policy: MergePolicy, ledger: SignoffLedger | None = None,
) -> MergeDecision:
    paths = scope_paths(report)
    required: list[str] = []
    for gate in plan_migration(report).manual_gates:
        if gate.evidence_id and in_scope_gate(report, gate.evidence_id, paths):
            required.append(gate.evidence_id)
    current = ledger is not None and ledger.report_id == report.report_id and ledger.current
    decisions = {
        row.gate_id: row.decision for row in ledger.audit
        if (row.report_id, row.repository_id, row.merge_base_sha, row.head_sha)
        == (report.report_id, report.repository_id, report.merge_base_sha, report.head_sha)
    } if ledger and current else {}
    unapproved = [gate for gate in required if decisions.get(gate) != "approved"]
    observed = Counter(finding.certainty.value for finding in report.findings)
    counts = {certainty: observed[certainty] for certainty in _SEVERITY}
    counts.update(required_gates=len(required), approved_gates=len(required) - len(unapproved))
    blockers = [
        code for condition, code in (
            (report.head_sha is None, "working_tree_preview"),
            (policy.expected_head is not None and policy.expected_head != report.head_sha,
             "head_sha_mismatch"),
            (ledger is not None and not current and report.head_sha is not None, "stale_report"),
            (report.coverage == "partial" and not policy.allow_partial_coverage,
             "partial_coverage"),
            (policy.fail_on_confirmed and counts["confirmed"] > 0, "confirmed_findings"),
            (policy.fail_on_inferred and counts["inferred"] > 0, "inferred_findings"),
            (any(decisions.get(gate) == "rejected" for gate in required), "rejected_gates"),
            (policy.fail_on_unapproved_gates and bool(unapproved), "unapproved_gates"),
        ) if condition
    ]
    return MergeDecision(
        report_id=report.report_id, repository_id=report.repository_id,
        merge_base_sha=report.merge_base_sha, head_sha=report.head_sha,
        passed=not blockers, blockers=blockers, counts=counts,
        unapproved_gates=unapproved, policy=policy,
    )


def _location(
    path: str, line: int | None, end_line: int | None = None,
) -> list[dict[str, object]]:
    if line is None or line < 1:
        return []
    cell = _CELL.fullmatch(path)
    try:
        uri = quote(str(source_path(cell[1] if cell else path)), safe="/")
    except HistoryError:
        return []
    region = {"startLine": 1 if cell else line}
    if end_line is not None and not cell:
        region["endLine"] = end_line
    location: dict[str, object] = {
        "physicalLocation": {"artifactLocation": {"uri": uri}, "region": region},
    }
    if cell:
        location["properties"] = {"notebookCell": int(cell[2]), "cellLine": line}
    return [location]


def sarif_document(report: CompareReport) -> dict[str, object]:
    rules: dict[str, str] = {}
    results: list[dict[str, object]] = []
    nodes = {node.id: node for node in report.graph.nodes} if report.graph else {}
    for index, finding in enumerate(report.findings):
        rule = f"impact/{finding.finding_kind}"
        rules[rule] = finding.finding_kind.replace("_", " ")
        head = [item for item in finding.evidence if item.revision == "head"]
        consumer = nodes.get(finding.consumer_id)
        evidence = next(
            (item for item in head if consumer and item.file == consumer.file),
            head[-1] if head else None,
        )
        fingerprint = sha256("\0".join((
            rule, finding.target_id, finding.consumer_id,
            evidence.file if evidence else "",
            finding.writer.writer_id if finding.writer else "",
        )).encode()).hexdigest()
        results.append({
            "ruleId": rule,
            "level": _SEVERITY[finding.certainty.value],
            "message": {"text": f"{finding.consumer_id} depends on {finding.target_id}"},
            "locations": (
                _location(evidence.file, evidence.line, evidence.end_line) if evidence else []
            ),
            "partialFingerprints": {"impactAnalyserFinding/v1": fingerprint},
            "properties": {
                "findingId": f"/findings/{index}", "certainty": finding.certainty.value,
                "sourceRule": finding.rule_id,
            },
        })
    paths = scope_paths(report)
    for index, diag in enumerate(report.diagnostics):
        if diag.revision != "head" or diag.file not in paths:
            continue
        rule = f"coverage/{diag.rule_id}"
        rules[rule] = "Incomplete static evidence"
        results.append({
            "ruleId": rule, "level": "note", "message": {"text": diag.reason},
            "locations": _location(diag.file or "", diag.line),
            "properties": {"diagnosticId": f"/diagnostics/{index}", "certainty": "unknown"},
        })
    ordered_rules = sorted(rules)
    rule_indices = {identity: index for index, identity in enumerate(ordered_rules)}
    for result in results:
        result["ruleIndex"] = rule_indices[str(result["ruleId"])]
    return {
        "$schema": _SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "ImpactAnalyser", "version": __version__,
                "rules": [{"id": rule, "shortDescription": {"text": rules[rule]}}
                          for rule in ordered_rules],
            }},
            "results": results,
            "properties": {
                "reportId": str(report.report_id), "coverage": report.coverage,
                "comparisonMode": report.comparison_mode,
            },
        }],
    }
