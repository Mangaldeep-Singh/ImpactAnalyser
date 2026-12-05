"""Streamlit entry point for local comparison and report inspection."""

import streamlit as st

from impactanalyser.api.service import (
    CompareRequest,
    GateDetail,
    InvalidComparison,
    ReportDetail,
    ReportService,
    StoreUnavailable,
    canonical_report_id,
)
from impactanalyser.core.models import Certainty
from impactanalyser.history.models import SourceFindingEvidence
from impactanalyser.ui.view_model import blast_chart, filter_impacts, impacts, summary


def _comparison(service: ReportService) -> None:
    st.subheader("Compare revisions")
    with st.form("compare"):
        repo = st.text_input("Local repository path", value=".", max_chars=4096)
        base = st.text_input("Base branch or ref", value="main", max_chars=512)
        head = st.text_input("Target branch or ref", value="HEAD", max_chars=512)
        synthesis = st.checkbox("Offline AI synthesis", value=True)
        plan = st.checkbox("Migration planning", value=True)
        verify = st.checkbox("Structural verification", value=True)
        submitted = st.form_submit_button("Run comparison", type="primary")
    if submitted:
        st.session_state.pop("active_report", None)
        try:
            with st.spinner("Comparing committed revisions…"):
                detail = service.compare(
                    CompareRequest(
                        repo_path=repo,
                        base=base,
                        head=head,
                        include_synthesis=synthesis,
                        include_plan=plan,
                        include_verification=verify,
                    )
                )
        except (InvalidComparison, StoreUnavailable, ValueError) as exc:
            message = str(exc) if isinstance(exc, InvalidComparison) else "Comparison unavailable."
            st.error(message)
        else:
            st.session_state["active_report"] = detail


def _stored_reports(service: ReportService) -> None:
    st.subheader("Stored reports")
    try:
        reports = service.list_reports()
    except StoreUnavailable:
        st.error("Report store unavailable.")
        return
    if not reports:
        st.caption("No reports have been stored yet.")
    labels = {
        str(row.report_id): (
            f"{row.requested_base} → {row.requested_head} · {row.created_at:%Y-%m-%d %H:%M UTC}"
        )
        for row in reports
    }
    with st.form("stored"):
        listed = st.selectbox(
            "Recent comparisons", labels, format_func=labels.__getitem__, index=None
        )
        typed = st.text_input("Or enter report ID", max_chars=36)
        submitted = st.form_submit_button("Load report")
    if not submitted:
        return
    st.session_state.pop("active_report", None)
    try:
        identity = canonical_report_id(typed or listed or "")
    except ValueError:
        st.error("Choose a comparison or enter a valid report ID.")
        return
    try:
        detail = service.get(identity)
    except StoreUnavailable:
        st.error("Report store unavailable.")
        return
    if detail is None:
        st.error("Report not found or expired.")
        return
    st.session_state["active_report"] = detail


def _summary(detail: ReportDetail) -> None:
    counts = summary(detail)
    st.subheader(f"{detail.report.requested_base} → {detail.report.requested_head}")
    st.caption(
        f"Head {detail.report.head_sha} · Base {detail.report.merge_base_sha}"
        f" · Coverage {detail.report.coverage} · Report {detail.report.report_id}"
    )
    values: tuple[tuple[str, int | str], ...] = (
        ("Confirmed impacts", counts.confirmed),
        ("Inferred impacts", counts.inferred),
        ("Safe additions", counts.additions),
        ("Changed-scope unknowns", counts.changed_scope_unknowns),
        ("Baseline diagnostics", counts.baseline_diagnostics),
        ("Verification", counts.verification),
    )
    for row in (values[:3], values[3:]):
        for column, (label, value) in zip(st.columns(3), row, strict=True):
            column.metric(label, value)


def _evidence(item: SourceFindingEvidence) -> None:
    end = f"–{item.end_line}" if item.end_line and item.end_line != item.line else ""
    st.text(f"{item.revision} · {item.file}:{item.line}{end} · {item.rule_id}")
    if item.adapter or item.certainty:
        st.text(f"{item.adapter or 'Source'} · {item.certainty or 'certainty unspecified'}")
    if item.snippet:
        st.code(item.snippet, language=None)


def _blast_radius(detail: ReportDetail) -> None:
    report = detail.report
    rows = impacts(report)
    targets = sorted({row.finding.target_id for row in rows})
    st.subheader("Blast radius")
    if not targets:
        st.info("No impacted consumers were found in the available evidence.")
        if report.safe_additions:
            with st.expander("Safe addition evidence"):
                for addition in report.safe_additions:
                    _evidence(addition)
        return
    target = st.selectbox("Graph target", targets)
    chart = blast_chart(report, target) if target is not None else None
    if chart is not None:
        st.vega_lite_chart(chart, theme=None)
        st.caption("Hover for evidence context. Drag to pan and scroll to zoom.")
    else:
        st.info("This report has no stored graph paths.")

    st.subheader("Impacted existing code")
    left, middle, right = st.columns(3)
    certainty = left.selectbox("Certainty", ["All", *(item.value for item in Certainty)])
    path = middle.text_input("Application or file path")
    inspector_target = right.selectbox("Target symbol", ["All", *targets])
    filtered = filter_impacts(
        rows,
        certainty=certainty if certainty and certainty != "All" else "",
        path=path,
        target=inspector_target if inspector_target and inspector_target != "All" else "",
    )
    if not filtered:
        st.info("No findings match these filters.")
        return
    st.dataframe(
        [
            {
                "Finding": row.finding_id,
                "Certainty": row.finding.certainty.value,
                "Consumer": row.finding.consumer_id,
                "File": row.file,
                "Target": row.finding.target_id,
            }
            for row in filtered
        ],
        hide_index=True,
    )
    labels = {row.finding_id: f"{row.finding.consumer_id} · {row.finding_id}" for row in filtered}
    selection = st.selectbox("Inspect a finding", labels, format_func=labels.__getitem__)
    if selection is None:
        return
    row = next(item for item in filtered if item.finding_id == selection)
    st.text(f"{row.finding.rule_id} · confidence {row.finding.confidence:.2f}")
    for item in row.finding.evidence:
        _evidence(item)
    st.subheader("Dependency hops")
    if not row.hops:
        st.caption("No hop paths were stored for this finding.")
    for index, hop in enumerate(row.hops, 1):
        with st.expander(
            f"Hop {index} · {hop.relationship} · {hop.certainty.value}",
            expanded=index == 1,
        ):
            st.text(f"{hop.target_id} ← {hop.source_id}")
            for item in hop.evidence:
                _evidence(item)


def _gate_rows(gates: list[GateDetail]) -> None:
    if not gates:
        st.caption("No matching manual-review gates.")
        return
    st.dataframe(
        [
            {
                "Citation": row.gate.evidence_id or "",
                "Rule": row.diagnostic.rule_id if row.diagnostic else "",
                "File": row.diagnostic.file if row.diagnostic else "",
                "Line": row.diagnostic.line if row.diagnostic else None,
                "Reason": row.diagnostic.reason if row.diagnostic else row.gate.reason,
            }
            for row in gates
        ],
        hide_index=True,
    )


def _gates(detail: ReportDetail) -> None:
    st.subheader(f"In-scope changed-target gates · {len(detail.gates.in_scope)}")
    _gate_rows(detail.gates.in_scope)
    with st.expander(f"Repo-wide baseline diagnostics · {len(detail.gates.baseline)}"):
        term = st.text_input("Filter baseline by rule, path, or reason").casefold()
        _gate_rows(
            [
                row
                for row in detail.gates.baseline
                if not term
                or term in row.gate.reason.casefold()
                or (
                    row.diagnostic
                    and term
                    in (
                        f"{row.diagnostic.rule_id} {row.diagnostic.file} {row.diagnostic.reason}"
                    ).casefold()
                )
            ]
        )


def _synthesis(detail: ReportDetail) -> None:
    result = detail.synthesis
    if result is None:
        st.info("Offline synthesis was not requested for this report.")
        return
    st.caption(
        f"Coverage {result.coverage} · {result.omitted_findings} findings and "
        f"{result.omitted_diagnostics} diagnostics omitted by evidence budgets"
    )
    for specialist in result.specialists:
        with st.expander(specialist.role.value.replace("_", " ").title(), expanded=True):
            if specialist.fallback:
                st.warning(f"Deterministic fallback · {specialist.fallback}")
            if not specialist.claims:
                st.caption("No claims within this specialist’s evidence scope.")
            for claim in specialist.claims:
                st.text(f"[{claim.certainty.value}] {claim.statement}")
                st.text(f"{claim.finding_id} · {', '.join(claim.evidence_ids)}")


def _migration(detail: ReportDetail) -> None:
    plan = detail.migration_plan
    if plan is None:
        st.info("Migration planning was not requested for this report.")
        return
    labels = {
        "additive": "Safe additive fast path",
        "phased": "Phased rollout",
        "review": "Manual planning review",
    }
    st.subheader(labels[plan.strategy])
    st.caption(f"{len(plan.consumers)} consumers · {len(plan.manual_gates)} manual-review gates")
    for step in plan.steps:
        with st.expander(step.phase.value.title(), expanded=True):
            st.write(step.action)
            st.write(f"Rollback trigger — {step.rollback_trigger}")
            for check in step.checks:
                st.write(check)
    st.subheader("Verification checks")
    if detail.verification is None:
        st.caption("Structural verification was not requested.")
        return
    st.dataframe(
        [
            {
                "Result": item.status,
                "Check": item.name,
                "Evidence": item.evidence_id or "",
                "Detail": item.detail,
            }
            for item in detail.verification.checks
        ],
        hide_index=True,
    )


def main() -> None:
    st.set_page_config(page_title="ImpactAnalyser", page_icon="◎", layout="wide")
    st.title("ImpactAnalyser")
    st.caption("Read-only revision comparison")
    service = ReportService.from_environment()
    with st.sidebar:
        workflow = st.radio("Workflow", ["New comparison", "Load report"])
        if workflow == "Load report":
            _stored_reports(service)
        else:
            _comparison(service)
    detail = st.session_state.get("active_report")
    if not isinstance(detail, ReportDetail):
        st.info("Run a comparison or load a stored report to inspect its impact.")
        return
    _summary(detail)
    graph, gates, brief, migration = st.tabs(
        [
            "Blast radius & code",
            "Manual-review gates",
            "Grounded AI risk brief",
            "Migration & verification",
        ]
    )
    with graph:
        _blast_radius(detail)
    with gates:
        _gates(detail)
    with brief:
        _synthesis(detail)
    with migration:
        _migration(detail)


if __name__ == "__main__":
    main()
