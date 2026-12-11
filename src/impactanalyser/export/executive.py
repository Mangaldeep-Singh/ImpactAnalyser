"""Render portable reports with inert text from findings, synthesis and audits."""

import re
from collections import Counter
from enum import StrEnum
from html import escape
from typing import TYPE_CHECKING

from impactanalyser.agents import synthesize
from impactanalyser.governance import SignoffLedger
from impactanalyser.migration.planning import plan_migration

if TYPE_CHECKING:
    from impactanalyser.api.service import ReportDetail

_FINDINGS_LIMIT = 40
_AUDIT_LIMIT = 40
_STYLE = """
body{max-width:70rem;margin:2rem auto;padding:0 1rem;font:16px/1.55 system-ui;color:#172129}
h1,h2{line-height:1.2} table{border-collapse:collapse;width:100%;overflow-wrap:anywhere}
th,td{padding:.55rem;text-align:left;border-bottom:1px solid #ceD6dc;vertical-align:top}
th{background:#edf2f4}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));
gap:.6rem}.metric{padding:.7rem;border:1px solid #aebcc7;border-radius:.4rem}
code{overflow-wrap:anywhere} @media print{body{margin:0}}
"""


class ExecutiveFormat(StrEnum):
    MARKDOWN = "markdown"
    HTML = "html"


def _markdown(value: str) -> str:
    value = escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", value).replace("@", "&#64;")


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]], html: bool) -> str:
    if not rows:
        return "<p>None recorded.</p>" if html else "None recorded."
    if html:
        head = "".join(f"<th scope='col'>{escape(item)}</th>" for item in headers)
        body = "".join(
            "<tr>" + "".join(f"<td>{escape(item)}</td>" for item in row) + "</tr>" for row in rows
        )
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    return "\n".join([
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(map(_markdown, row)) + " |" for row in rows),
    ])


def render_executive(
    detail: "ReportDetail", format: ExecutiveFormat, ledger: SignoffLedger | None = None,
) -> str:
    report = detail.report
    synthesis = detail.synthesis or synthesize(report)
    plan = detail.migration_plan or plan_migration(report, synthesis)
    counts = Counter(f.certainty.value for f in report.findings)
    metrics = {
        "Confirmed": counts["confirmed"],
        "Inferred": counts["inferred"],
        "Unknown findings": counts["unknown"],
        "Safe additions": len(report.safe_additions),
        "In-scope gates": len(detail.gates.in_scope),
        "Baseline diagnostics": len(detail.gates.baseline),
    }
    sections: list[tuple[str, tuple[str, ...], list[tuple[str, ...]]]] = []
    edges = {edge.id: edge for edge in report.graph.edges} if report.graph else {}
    paths = {path.finding_id: path.edge_ids for path in report.graph.paths} if report.graph else {}
    order = {"confirmed": 0, "inferred": 1, "unknown": 2}
    selected = sorted(
        enumerate(report.findings), key=lambda pair: (order[pair[1].certainty.value], pair[0])
    )[:_FINDINGS_LIMIT]
    sections.append((
        "Top impacted consumers", ("Finding", "Target", "Consumer", "Evidence", "Hops"),
        [
            (
                f"{finding.certainty.value} · {finding.finding_kind}",
                finding.target_id, finding.consumer_id,
                "; ".join(
                    f"{span.revision} {span.file}:{span.line}" for span in finding.evidence[:8]
                ),
                " ← ".join(
                    [finding.target_id, *(edges[key].source_id
                     for key in paths.get(f"/findings/{index}", ())[:12] if key in edges)]
                ),
            )
            for index, finding in selected
        ],
    ))
    statuses = {item.gate_id: item.status for item in ledger.gates} if ledger else {}
    sections.append(("In-scope manual gates", ("Citation", "Status", "Reason"), [
        (row.gate.evidence_id or "", statuses.get(row.gate.evidence_id or "", "pending"),
         row.gate.reason)
        for row in detail.gates.in_scope[:_AUDIT_LIMIT]
    ]))
    sections.append((
        "Sign-off audit", ("Gate", "Reviewer", "Decision", "Rationale", "Ticket", "UTC"), [
        (row.gate_id, row.reviewer, row.decision, row.rationale, row.ticket_ref or "",
         row.created_at.isoformat())
        for row in reversed(ledger.audit[-_AUDIT_LIMIT:])
    ] if ledger else []))
    sections.append(("Grounded AI risk brief",
        ("Specialist", "Certainty", "Claim", "Finding and evidence", "Fallback"), [
        (role.role.value, claim.certainty.value, claim.statement,
         " · ".join((claim.finding_id, *claim.evidence_ids)), role.fallback or "")
        for role in synthesis.specialists for claim in role.claims
    ]))
    sections.append(("Migration phases", ("Phase", "Action", "Rollback trigger", "Checks"), [
        (step.phase.value, step.action, step.rollback_trigger, "; ".join(step.checks))
        for step in plan.steps
    ]))
    verification = detail.verification.status if detail.verification else "unavailable"
    identity = (
        f"Working-tree preview {report.working_tree_digest}. "
        "Release sign-off requires a committed comparison."
        if report.head_sha is None else f"Head {report.head_sha}"
    )
    context = (
        f"{identity} · Base {report.merge_base_sha} · Coverage {report.coverage} · "
        f"Verification {verification} · Migration strategy {plan.strategy} · "
        f"Report {report.report_id}"
    )
    fallbacks = ", ".join(role.fallback for role in synthesis.specialists if role.fallback)
    notes = (
        f"Showing up to {_FINDINGS_LIMIT} findings and {_AUDIT_LIMIT} gate or audit rows. "
        f"Synthesis omitted {synthesis.omitted_findings} findings and "
        f"{synthesis.omitted_diagnostics} diagnostics. "
        f"Provider fallbacks: {fallbacks or 'none'}."
    )
    if format == ExecutiveFormat.HTML:
        cards = "".join(
            f"<div class='metric'><strong>{value}</strong><br>{label}</div>"
            for label, value in metrics.items()
        )
        content = "".join(
            f"<h2>{title}</h2>{_table(headers, rows, True)}" for title, headers, rows in sections
        )
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>ImpactAnalyser executive report</title>"
            f"<style>{_STYLE}</style></head><body><main><h1>ImpactAnalyser executive report</h1>"
            f"<p>{escape(context)}</p><div class='metrics'>{cards}</div>"
            f"<p>{escape(notes)}</p>{content}</main></body></html>\n"
        )
    return "\n\n".join([
        "# ImpactAnalyser executive report", _markdown(context),
        "\n".join(f"- **{label}**: {value}" for label, value in metrics.items()),
        _markdown(notes),
        *(f"## {title}\n\n{_table(headers, rows, False)}" for title, headers, rows in sections),
    ]) + "\n"
