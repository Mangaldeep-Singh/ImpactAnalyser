"""Streamlit entry point for local comparison and report inspection."""

import re
from collections import Counter

import streamlit as st

from impactanalyser.api.service import (
    CallersRequest,
    CompareRequest,
    GateDetail,
    InvalidComparison,
    ProfileRequest,
    ReportDetail,
    ReportService,
    SourceSearchRequest,
    StoreUnavailable,
    canonical_report_id,
)
from impactanalyser.core.models import Certainty, DependencyEdge
from impactanalyser.export.executive import ExecutiveFormat, render_executive
from impactanalyser.governance import Decision, GateStatus, SignoffLedger, SignoffRequest
from impactanalyser.history.callers import CallerReport
from impactanalyser.history.models import SourceFindingEvidence
from impactanalyser.history.search import SearchMode, SearchReport
from impactanalyser.languages.registry import REGISTRY, RepositoryProfile
from impactanalyser.migration.planning import verify_migration
from impactanalyser.ui.ref_selectors import discover_refs, reset_ref_keys, select_ref
from impactanalyser.ui.view_model import ImpactRow, blast_chart, filter_impacts, impacts, summary

_FINDING_LABELS = {
    "schema_change": "Schema or contract change",
    "call_graph": "Callable dependency",
    "behavioral_body_change": "Callable body review",
    "behavioral_write_to_read": "Data write to reader",
    "python_signature_break": "Python signature compatibility",
    "typescript_signature_break": "TypeScript signature compatibility",
    "javascript_signature_break": "JavaScript signature compatibility",
    "java_signature_break": "Java signature compatibility",
    "ml_training_serving_skew": "Training-serving skew",
}
_LAYER_LABELS = {"api": "API", "backend": "Backend", "database": "Database", "ml": "ML / Notebooks"}


def _call_site(hop: DependencyEdge) -> None:
    st.text(f"{hop.target_id} ← {hop.source_id} · {hop.certainty.value}")
    for evidence in hop.evidence:
        st.text(f"Source · {evidence.file}:{evidence.line} · {evidence.rule_id}")
        if evidence.snippet:
            st.code(evidence.snippet, language=None)


_SOURCE_SEARCH_MODES: dict[str, SearchMode] = {
    "Callable wildcard": "callable",
    "Python identifier": "identifier",
    "Literal text": "text",
    "Regular expression": "regex",
}


def _clear_caller_search() -> None:
    st.session_state.pop("caller_report", None)
    st.session_state.pop("source_search", None)


def _caller_lookup(service: ReportService) -> None:
    with st.sidebar:
        selection = st.selectbox(
            "Search mode", ["Exact callable", *_SOURCE_SEARCH_MODES],
            on_change=_clear_caller_search,
        )
        repo = st.text_input("Local repository path", value=".", max_chars=4096, key="caller_repo")
        refs, refreshed = discover_refs(
            service, repo, key="caller_refs", refresh_label="Refresh branches",
            reset=lambda: reset_ref_keys("caller_ref"),
        )
        if refreshed or refs is None:
            _clear_caller_search()
        if refs is None:
            return
        ref = select_ref(
            refs, "Branch or ref", key="caller_ref", custom_label="Caller custom ref or commit SHA",
            on_change=_clear_caller_search,
        )
    mode = _SOURCE_SEARCH_MODES.get(selection or "")
    with st.sidebar.form("caller_lookup"):
        query = st.text_input(
            "Search query" if mode else "Callable name or canonical ID", max_chars=512,
        )
        submitted = st.form_submit_button(
            "Search committed source" if mode else "Look up callers", type="primary",
            disabled=ref is None,
        )
    if submitted and ref is not None:
        _clear_caller_search()
        try:
            with st.spinner("Reading the committed revision…"):
                if mode:
                    search = SourceSearchRequest(repo_path=repo, ref=ref, mode=mode, query=query)
                    st.session_state["source_search"] = (search, service.search(search))
                else:
                    caller = CallersRequest(repo_path=repo, ref=ref, symbol=query)
                    st.session_state["caller_report"] = service.callers(caller)
        except ValueError as exc:
            message = str(exc) if isinstance(exc, InvalidComparison) else "Enter a search value."
            st.error(message)
    if mode:
        if saved := st.session_state.get("source_search"):
            _search_results(service, *saved)
        elif not submitted:
            st.info("Enter a query to search a committed revision.")
    else:
        _render_callers(st.session_state.get("caller_report"))


def _search_results(
    service: ReportService, request: SourceSearchRequest, results: SearchReport,
) -> None:
    st.subheader("Search matches")
    st.caption(f"Commit {results.commit_sha} · {len(results.matches)} matches")
    if results.limited:
        st.warning("Showing the first 100 matches. Narrow the search to see other matches.")
    if results.skipped_files:
        st.caption(f"{results.skipped_files} files were skipped within the scanned scope.")
    if not results.matches:
        st.info("No matches found in the scanned source.")
        return
    if request.mode != "callable":
        st.dataframe(
            [
                {"File": row.file, "Line": row.line, "Source": row.snippet}
                for row in results.matches
            ],
            hide_index=True,
        )
        return
    options = {
        row.symbol: f"{row.symbol} · {row.file}:{row.line}" for row in results.matches if row.symbol
    }
    target = st.selectbox("Matching callable", options, format_func=options.__getitem__)
    if target and st.button("Show callers for selected match"):
        st.session_state.pop("caller_report", None)
        try:
            caller = CallersRequest(
                repo_path=request.repo_path, ref=results.commit_sha, symbol=target,
            )
            st.session_state["caller_report"] = (target, service.callers(caller))
        except InvalidComparison as exc:
            st.error(str(exc))
    if (selected := st.session_state.get("caller_report")) and selected[0] == target:
        _render_callers(selected[1])


def _render_callers(report: CallerReport | None) -> None:
    if not isinstance(report, CallerReport):
        st.info("Choose a committed ref and enter a callable name or canonical ID.")
        return
    st.subheader("Static callers")
    st.text(report.target_canonical_id)
    st.caption(f"Commit {report.commit_sha} · {len(report.callers)} callers")
    if not report.direct_calls:
        st.info("No direct call sites were resolved in the available source.")
    else:
        with st.expander(f"Direct call sites · {len(report.direct_calls)}"):
            for hop in report.direct_calls:
                _call_site(hop)
    if report.callers:
        labels = {
            caller.caller_id: (
                f"{caller.caller_id} · {caller.certainty.value} · {len(caller.hops)} hops"
            )
            for caller in report.callers
        }
        selected = st.selectbox("Inspect a caller path", labels, format_func=labels.__getitem__)
        for caller in report.callers:
            if caller.caller_id == selected:
                for hop in caller.hops:
                    _call_site(hop)
                break


def _profile_languages(
    service: ReportService, repo: str, base: str, head: str, *, refresh: bool,
) -> list[str] | None:
    inputs = repo, base, head
    previous = st.session_state.get("profile_inputs")
    if inputs != previous or refresh:
        if previous is not None and inputs != previous:
            st.session_state.pop("active_report", None)
        old = st.session_state.pop("language_profile", None)
        st.session_state["profile_inputs"] = inputs
        st.session_state.pop("profile_error", None)
        try:
            request = ProfileRequest(repo_path=repo, ref=head)
            with st.spinner("Profiling committed languages…"):
                profile = service.profile(request, base=base)
        except ValueError as exc:
            if refresh or previous is not None:
                st.session_state.pop("active_report", None)
            st.session_state["profile_error"] = (
                str(exc) if isinstance(exc, InvalidComparison) else "Enter a repository and ref."
            )
            st.session_state.pop("profile_selection", None)
        else:
            st.session_state["language_profile"] = profile
            old_keys = {row.key for row in old.supported_languages} if old else set()
            if inputs != previous or old_keys != {row.key for row in profile.supported_languages}:
                st.session_state.pop("profile_selection", None)
    if error := st.session_state.get("profile_error"):
        st.error(f"Language profile unavailable. {error}")
    result = st.session_state.get("language_profile")
    if not isinstance(result, RepositoryProfile):
        return None
    labels = {row.key: f"{row.label} ({row.file_count})" for row in result.supported_languages}
    if result.unsupported_languages:
        unsupported = ", ".join(
            f"{row.label} ({row.file_count})" for row in result.unsupported_languages
        )
        st.caption(f"Unsupported families in target revision · {unsupported}")
    if result.skipped_files:
        st.caption(f"Entries skipped while profiling · {result.skipped_files}")
    if not labels:
        st.caption("No supported languages detected in the target revision.")
        return None
    selected = st.multiselect(
        "Languages to analyze", labels, default=list(labels), key="profile_selection",
        format_func=labels.__getitem__,
        help="File counts refer to the target revision. Deselect families to narrow analysis.",
    )
    return list(selected) if set(selected) != labels.keys() else None


def _clear_comparison() -> None:
    st.session_state.pop("active_report", None)


def _clear_language_profile() -> None:
    for key in ("language_profile", "profile_inputs", "profile_error", "profile_selection"):
        st.session_state.pop(key, None)


def _comparison(service: ReportService) -> None:
    st.subheader("Compare revisions")
    repo = st.text_input("Local repository path", value=".", max_chars=4096, key="comparison_repo")
    refs, refreshed = discover_refs(
        service, repo, key="comparison_refs", refresh_label="Refresh branches and languages",
        reset=lambda: reset_ref_keys("base_ref", "target_ref"),
    )
    if refreshed or refs is None:
        _clear_comparison()
    if refs is None:
        _clear_language_profile()
        return
    base = select_ref(
        refs, "Base branch or ref", key="base_ref", suggested_base=True,
        custom_label="Base custom ref or commit SHA", on_change=_clear_comparison,
    )
    preview = st.toggle(
        "Preview uncommitted local changes (working tree)",
        key="working_tree",
        on_change=st.session_state.pop,
        args=("active_report", None),
    )
    head = select_ref(
        refs, "Target branch or ref", key="target_ref", disabled=preview,
        custom_label="Target custom ref or commit SHA", on_change=_clear_comparison,
    )
    languages = None
    if not preview and base is not None and head is not None:
        languages = _profile_languages(service, repo, base, head, refresh=refreshed)
    else:
        _clear_language_profile()
    if preview:
        st.caption("The preview analyzes all supported source families present on disk.")
    with st.form("compare"):
        synthesis = st.checkbox("Offline AI synthesis", value=True)
        plan = st.checkbox("Migration planning", value=True)
        verify = st.checkbox("Structural verification", value=True)
        submitted = st.form_submit_button(
            "Run comparison", type="primary",
            disabled=base is None or (not preview and head is None),
        )
    if submitted and base is not None:
        st.session_state.pop("active_report", None)
        try:
            with st.spinner("Analyzing working tree…" if preview else "Comparing revisions…"):
                detail = service.compare(
                    CompareRequest(
                        repo_path=repo,
                        base=base,
                        head=None if preview else head,
                        working_tree=preview,
                        include_synthesis=synthesis,
                        include_plan=plan,
                        include_verification=verify,
                        languages=languages,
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
    report = detail.report
    preview = report.comparison_mode == "working_tree"
    if preview:
        st.warning("Working-tree preview. Release sign-off requires a committed comparison.")
    counts = summary(detail)
    target = "Working tree" if preview else report.requested_head
    st.subheader(f"{report.requested_base} → {target}")
    identity = f"Fingerprint {report.working_tree_digest}" if preview else f"Head {report.head_sha}"
    st.caption(
        f"{identity} · Base {report.merge_base_sha}"
        f" · Coverage {report.coverage} · Report {report.report_id}"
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
    if counts.behavioral:
        st.caption(f"{counts.behavioral} findings are behavioral reviews.")


def _evidence(item: SourceFindingEvidence) -> None:
    end = f"–{item.end_line}" if item.end_line and item.end_line != item.line else ""
    st.text(f"{item.revision} · {item.file}:{item.line}{end} · {item.rule_id}")
    if item.adapter or item.certainty:
        st.text(f"{item.adapter or 'Source'} · {item.certainty or 'certainty unspecified'}")
    if item.snippet:
        st.code(item.snippet, language=None)


def _finding_evidence(pointer: str, index: int, item: SourceFindingEvidence) -> None:
    st.text(f"Evidence {index} · {pointer}/evidence/{index}")
    _evidence(item)


def _consumer_filters(rows: list[ImpactRow], *, graph: bool = False) -> tuple[str, str]:
    left, right = st.columns(2)
    prefix = "Graph consumer" if graph else "Consumer"
    layers = sorted({row.layer for row in rows if row.layer})
    layer = left.selectbox(
        f"{prefix} layer", ["", *layers], format_func=lambda key: _LAYER_LABELS.get(key, "All"),
    )
    languages = sorted({
        row.language for row in rows if row.language and (not layer or row.layer == layer)
    })
    language = right.selectbox(
        f"{prefix} language", ["", *languages],
        format_func=lambda key: REGISTRY[key].label if key else "All",
    )
    return layer or "", language or ""


def _blast_radius(service: ReportService, detail: ReportDetail) -> None:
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
    graph_layer, graph_language = _consumer_filters(rows, graph=True)
    visible = filter_impacts(rows, layer=graph_layer, language=graph_language)
    graph_targets = sorted({row.finding.target_id for row in visible})
    target = st.selectbox("Graph target", graph_targets)
    chart = (
        blast_chart(report, target, finding_ids={row.finding_id for row in visible})
        if target is not None else None
    )
    if chart is not None:
        st.vega_lite_chart(chart, theme=None)
        st.caption("Hover for evidence context. Drag to pan and scroll to zoom.")
    elif visible:
        st.info("This report has no stored graph paths.")
    else:
        st.info("No consumers match these graph filters.")

    st.subheader("Impacted existing code")
    layer, language = _consumer_filters(rows)
    left, middle, right, last = st.columns(4)
    certainty = left.selectbox("Certainty", ["All", *(item.value for item in Certainty)])
    path = middle.text_input("Application or file path")
    inspector_target = right.selectbox("Target symbol", ["All", *targets])
    kinds = sorted({row.finding.finding_kind for row in rows})
    kind = last.selectbox(
        "Finding kind", ["All", *kinds], format_func=lambda value: _FINDING_LABELS.get(value, value)
    )
    filtered = filter_impacts(
        rows,
        certainty=certainty if certainty and certainty != "All" else "",
        path=path,
        target=inspector_target if inspector_target and inspector_target != "All" else "",
        kind=kind if kind and kind != "All" else "",
        layer=layer,
        language=language,
    )
    if not filtered:
        st.info("No findings match these filters.")
        return
    st.dataframe(
        [
            {
                "Finding": row.finding_id,
                "Certainty": row.finding.certainty.value,
                "Kind": _FINDING_LABELS[row.finding.finding_kind],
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
    if "_REMOVED" in row.finding.rule_id:
        st.caption(
            "The old target identity is absent at head. A drop or rename can cause this. "
            "Check the change evidence and the consumer's surviving reference."
        )
    writer = row.finding.writer
    if writer:
        with st.expander(f"Writer evidence · {writer.operation}", expanded=True):
            st.text(writer.writer_id)
            _evidence(writer.evidence)
    for index, item in enumerate(row.finding.evidence):
        _finding_evidence(row.finding_id, index, item)
    _source_context(service, detail, row)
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


def _source_context(service: ReportService, detail: ReportDetail, row: ImpactRow) -> None:
    with st.expander("Source context and base-vs-head diff"):
        st.caption(
            "Locations are unique and sorted by file and line. "
            "Evidence numbers follow report order."
        )
        choices = {(span.file, span.line) for span in row.finding.evidence}
        choices.update((span.file, span.line) for hop in row.hops for span in hop.evidence)
        if row.finding.writer:
            writer = row.finding.writer.evidence
            choices.add((writer.file, writer.line))
        selected = st.selectbox(
            "Evidence location", sorted(choices),
            format_func=lambda value: f"{value[0]}:{value[1]}",
        )
        if not selected or not st.toggle("Load source context", key=f"context-{row.finding_id}"):
            return
        try:
            result = service.evidence(detail.report.report_id, selected[0], selected[1], 5)
        except (InvalidComparison, StoreUnavailable) as exc:
            st.error(str(exc))
            return
        if result is None:
            st.info("The stored report is unavailable.")
            return
        for context in (result.base, result.head):
            st.text(f"{context.revision.title()} · {context.path} · {context.status}")
            if context.lines:
                st.code("\n".join(f"{line.line}: {line.text}" for line in context.lines))
        if result.diff:
            st.code(result.diff, language="diff")
        elif not result.truncated:
            st.caption("No source diff is available for this location.")
        if result.truncated:
            st.caption("The diff exceeded the display bounds. Use the source context for review.")


def _downloads(detail: ReportDetail, ledger: SignoffLedger | None) -> None:
    for format, label, suffix, mime in (
        (ExecutiveFormat.MARKDOWN, "Markdown", "md", "text/markdown"),
        (ExecutiveFormat.HTML, "HTML", "html", "text/html"),
    ):
        st.download_button(
            f"Download {label} report", render_executive(detail, format, ledger),
            file_name=f"impact-{detail.report.report_id}.{suffix}", mime=mime, on_click="ignore",
        )


def _gate_rows(gates: list[GateDetail], statuses: dict[str, GateStatus] | None = None) -> None:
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
                **({"Status": statuses.get(row.gate.evidence_id or "", "")} if statuses else {}),
            }
            for row in gates
        ],
        hide_index=True,
    )


def _gates(service: ReportService, detail: ReportDetail, ledger: SignoffLedger | None) -> None:
    st.subheader(f"In-scope changed-target gates · {len(detail.gates.in_scope)}")
    report_id = detail.report.report_id
    if detail.gates.in_scope and ledger is None:
        st.caption("The sign-off ledger is unavailable.")
    if ledger is not None and ledger.gates:
        counts = Counter(row.status for row in ledger.gates)
        colors: dict[GateStatus, str] = {
            "pending": "orange", "approved": "green", "rejected": "red", "stale": "gray",
        }
        st.markdown(" ".join(
            f":{color}-badge[{counts[status]} {status}]" for status, color in colors.items()
            if counts[status]
        ))
    _gate_rows(detail.gates.in_scope, {row.gate_id: row.status for row in ledger.gates}
               if ledger else None)
    if ledger is not None:
        if ledger.current and ledger.gates:
            with st.form(f"signoff-{report_id}", clear_on_submit=True):
                gate_id = st.selectbox("Manual gate", [row.gate_id for row in ledger.gates])
                reviewer = st.text_input("Reviewer", max_chars=128)
                decision: Decision = st.selectbox("Decision", ["approved", "rejected"])
                rationale = st.text_area("Rationale", max_chars=4000)
                ticket = st.text_input("Ticket reference (optional)", max_chars=200)
                submitted = st.form_submit_button("Record sign-off")
            if submitted and gate_id:
                try:
                    service.record_signoff(report_id, SignoffRequest(
                        gate_id=gate_id, reviewer=reviewer, decision=decision,
                        rationale=rationale, ticket_ref=ticket or None,
                    ))
                    st.session_state["active_report"] = service.get(report_id)
                except (InvalidComparison, StoreUnavailable) as exc:
                    st.error(str(exc))
                except ValueError:
                    st.error("Provide a reviewer and a rationale.")
                else:
                    st.rerun()
        else:
            st.caption("Sign-off requires a current committed comparison.")
        if ledger.audit:
            with st.expander("Sign-off audit history"):
                st.dataframe(
                    [
                        {
                            "Gate": entry.gate_id, "Reviewer": entry.reviewer,
                            "Decision": entry.decision, "Rationale": entry.rationale,
                            "Ticket": entry.ticket_ref, "UTC": entry.created_at.isoformat(),
                        }
                        for entry in reversed(ledger.audit)
                    ],
                    hide_index=True,
                )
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
    citations = dict.fromkeys(
        pointer
        for specialist in result.specialists
        for claim in specialist.claims
        for pointer in (claim.finding_id, *claim.evidence_ids)
    )
    if citations:
        with st.expander("Inspect a citation"):
            pointer = st.selectbox(
                "Report citation", list(citations), index=None,
                key=f"citation-{detail.report.report_id}",
            )
            if pointer is not None:
                _show_citation(detail, pointer)


def _show_citation(detail: ReportDetail, pointer: str) -> None:
    report = detail.report
    diagnostic_match = re.fullmatch(r"/diagnostics/([0-9]{1,10})", pointer)
    if diagnostic_match and (index := int(diagnostic_match[1])) < len(report.diagnostics):
        diagnostic = report.diagnostics[index]
        st.text(f"{pointer} · {diagnostic.rule_id} · {diagnostic.certainty}")
        st.text(diagnostic.reason)
        if diagnostic.file:
            location = diagnostic.file
            if diagnostic.line is not None:
                location = f"{location}:{diagnostic.line}"
            st.text(f"{diagnostic.revision or 'Revision unspecified'} · {location}")
        if diagnostic.snippet:
            st.code(diagnostic.snippet, language=None)
        return

    finding_match = re.fullmatch(r"(/findings/([0-9]{1,10}))(?:/evidence/([0-9]{1,10}))?", pointer)
    if finding_match and (index := int(finding_match[2])) < len(report.findings):
        finding = report.findings[index]
        evidence_index = int(finding_match[3]) if finding_match[3] is not None else None
        if evidence_index is None or evidence_index < len(finding.evidence):
            st.text(f"{finding_match[1]} · {finding.rule_id} · {finding.certainty.value}")
            st.text(f"{finding.target_id} ← {finding.consumer_id}")
            for number, item in enumerate(finding.evidence):
                if evidence_index is None or number == evidence_index:
                    _finding_evidence(finding_match[1], number, item)
            return
    st.info("This citation is unavailable in the stored report.")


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
    st.caption(
        "Preflight checks evaluate report, plan, and review evidence. "
        "Run operational tests separately and provide fresh evidence for post-step checks."
    )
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
        workflow = st.radio("Workflow", ["New comparison", "Load report", "Look up callers"])
        if workflow == "Load report":
            _stored_reports(service)
        elif workflow == "New comparison":
            _comparison(service)
    if workflow == "Look up callers":
        _caller_lookup(service)
        return
    detail = st.session_state.get("active_report")
    if not isinstance(detail, ReportDetail):
        st.info("Run a comparison or load a stored report to inspect its impact.")
        return
    try:
        ledger = service.signoffs(detail.report.report_id)
    except StoreUnavailable:
        ledger = None
    verification, plan = detail.verification, detail.migration_plan
    if verification is not None and plan is not None:
        if ledger is not None:
            result = verify_migration(detail.report, plan, ledger=ledger)
            detail = detail.model_copy(update={"verification": result})
        elif verification.status == "ready":
            detail = detail.model_copy(update={"verification": None})
    _summary(detail)
    _downloads(detail, ledger)
    graph, gates, brief, migration = st.tabs(
        [
            "Blast radius & code",
            "Manual-review gates",
            "Grounded AI risk brief",
            "Migration & verification",
        ]
    )
    with graph:
        _blast_radius(service, detail)
    with gates:
        _gates(service, detail, ledger)
    with brief:
        _synthesis(detail)
    with migration:
        _migration(detail)


if __name__ == "__main__":
    main()
