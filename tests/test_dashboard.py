from pathlib import Path
from subprocess import CompletedProcess

import pytest
from test_migration_planning import make_report
from typer.testing import CliRunner

from impactanalyser.api.service import ReportService
from impactanalyser.cli import main
from impactanalyser.core.models import Certainty
from impactanalyser.history.models import BlastEdge, BlastNode, BlastPath, BlastRadius, Diagnostic
from impactanalyser.ui.view_model import blast_chart, filter_impacts, impacts, summary

DASHBOARD = Path(__file__).parents[1] / "src" / "impactanalyser" / "ui" / "dashboard.py"


def test_dashboard_rejects_noncanonical_report_uuid(tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=30)
    ui.session_state["active_report"] = _detail("breaking")
    ui.run()
    ui.radio[0].set_value("Load report").run()
    next(field for field in ui.text_input if field.label == "Or enter report ID").set_value(
        "AAAAAAAA-0000-4000-8000-000000000001"
    )
    next(button for button in ui.button if button.label == "Load report").click().run()
    assert not ui.exception
    assert any("valid report ID" in error.value for error in ui.error)
    assert not ui.metric


def test_invalid_comparison_does_not_display_previous_report(tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    ui = testing.AppTest.from_file(str(DASHBOARD), default_timeout=30)
    ui.session_state["active_report"] = _detail("breaking")
    ui.run()
    next(field for field in ui.text_input if field.label == "Local repository path").set_value(
        "missing"
    ).run()
    assert not ui.exception
    assert any("missing or unavailable" in error.value for error in ui.error)
    assert not ui.metric


def _detail(case):
    report = make_report(breaking=case == "breaking", additive=case == "additive")
    if case == "breaking":
        finding = report.findings[0]
        edge = BlastEdge(
            id="/edges/0",
            source_id=finding.consumer_id,
            target_id=finding.target_id,
            relationship="reads",
            certainty=Certainty.CONFIRMED,
            evidence=finding.evidence,
        )
        report = report.model_copy(
            update={
                "graph": BlastRadius(
                    nodes=[
                        BlastNode(
                            id=finding.target_id,
                            name="email",
                            kind="column",
                            file="schema.sql",
                            line=1,
                        ),
                        BlastNode(
                            id=finding.consumer_id,
                            name="read",
                            kind="function",
                            file="apps/billing/consumer.py",
                            line=2,
                        ),
                    ],
                    edges=[edge],
                    paths=[
                        BlastPath(
                            finding_id="/findings/0",
                            target_id=finding.target_id,
                            consumer_id=finding.consumer_id,
                            certainty=edge.certainty,
                            edge_ids=[edge.id],
                        )
                    ],
                )
            }
        )
    if case in {"ambiguous", "oracle"}:
        rule = "link.ambiguous" if case == "ambiguous" else "oracle.dynamic_sql"
        report = report.model_copy(
            update={
                "coverage": "partial",
                "diagnostics": [
                    Diagnostic(rule_id=rule, reason="Unknown target", file="schema.sql", line=2),
                    Diagnostic(
                        rule_id=rule, reason="Unrelated baseline", file="legacy.sql", line=3
                    ),
                ],
            }
        )
    return ReportService._detail(report, (True, True, True))


def test_no_change_summary_keeps_diagnostics_outside_changed_scope():
    changed = _detail("ambiguous")
    assert summary(changed).changed_scope_unknowns == 1
    assert summary(changed).baseline_diagnostics == 1
    unchanged = changed.report.model_copy(update={"files": []})
    counts = summary(ReportService._detail(unchanged, (True, True, True)))
    assert counts.changed_scope_unknowns == 0
    assert counts.baseline_diagnostics == 2


def test_view_model_uses_witnessed_edges_and_source_paths():
    detail = _detail("breaking")
    (row,) = impacts(detail.report)
    assert row.file == "apps/billing/consumer.py"
    assert [hop.id for hop in row.hops] == ["/edges/0"]
    assert filter_impacts([row], certainty="confirmed", path="BILLING") == [row]
    assert filter_impacts([row], certainty="inferred") == []
    assert filter_impacts([row], target="unrelated") == []
    chart = blast_chart(detail.report, row.finding.target_id)
    assert chart and len(chart["layer"][0]["data"]["values"]) == 1
    assert chart["resolve"]["scale"]["color"] == "independent"
    assert chart["layer"][2]["mark"]["fill"] == "currentColor"
    assert chart["layer"][2]["encoding"]["x"]["scale"]["padding"] >= 78
    assert chart["layer"][2]["encoding"]["y"]["scale"]["padding"] > 13
    points = chart["layer"][1]["data"]["values"]
    assert [
        (p["symbol"], p["x"], p["y"]) for p in points if p["certainty"] == "changed target"
    ] == [(row.finding.target_id, 0.0, 0.0)]
    assert summary(detail).confirmed == 1


def test_graph_keeps_confirmed_intermediate_consumer_confirmed():
    report = _detail("breaking").report
    graph = report.graph
    edge = graph.edges[0]
    downstream = edge.model_copy(
        update={
            "id": "/edges/1",
            "source_id": "app",
            "target_id": edge.source_id,
            "certainty": Certainty.INFERRED,
        }
    )
    graph.edges.append(downstream)
    graph.paths.append(
        BlastPath(
            finding_id="/findings/1",
            target_id=edge.target_id,
            consumer_id="app",
            certainty=Certainty.INFERRED,
            edge_ids=[edge.id, downstream.id],
        )
    )
    chart = blast_chart(report, edge.target_id)
    colors = {point["symbol"]: point["certainty"] for point in chart["layer"][1]["data"]["values"]}
    assert colors[edge.source_id] == "confirmed"
    assert colors["app"] == "inferred"


@pytest.mark.parametrize(
    ("command", "module", "host_flag", "port_flag"),
    [
        ("serve", "uvicorn", "--host", "--port"),
        ("ui", "streamlit", "--server.address", "--server.port"),
    ],
)
def test_launch_commands_bind_to_loopback(monkeypatch, command, module, host_flag, port_flag):
    launched = []

    def run(arguments, *, check):
        launched.append(arguments)
        return CompletedProcess(arguments, returncode=0)

    monkeypatch.setattr(main, "find_spec", lambda _: True)
    monkeypatch.setattr(main.subprocess, "run", run)
    result = CliRunner().invoke(main.app, [command, "--port", "8123"])
    assert result.exit_code == 0
    (arguments,) = launched
    assert arguments[1:3] == ["-m", module]
    assert arguments[arguments.index(host_flag) + 1] == "127.0.0.1"
    assert arguments[arguments.index(port_flag) + 1] == "8123"
    assert CliRunner().invoke(main.app, [command, "--port", "0"]).exit_code == 2


@pytest.mark.parametrize(
    ("case", "metric", "value", "heading"),
    [
        ("breaking", "Confirmed impacts", "1", "Phased rollout"),
        ("additive", "Safe additions", "1", "Safe additive fast path"),
        ("ambiguous", "Changed-scope unknowns", "1", "Manual planning review"),
        ("oracle", "Changed-scope unknowns", "1", "Manual planning review"),
    ],
)
def test_dashboard_renders_report(case, metric, value, heading, monkeypatch, tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    app = AppTest.from_file(str(DASHBOARD), default_timeout=25)
    detail = _detail(case)
    app.run()
    app.radio[0].set_value("Load report").run()
    app.session_state["active_report"] = detail
    app.run()
    assert not app.exception
    assert next(item.value for item in app.metric if item.label == metric) == value
    assert heading in [item.value for item in app.subheader]
    assert [item.label for item in app.tabs] == [
        "Blast radius & code",
        "Manual-review gates",
        "Grounded AI risk brief",
        "Migration & verification",
    ]
    if case == "breaking":
        assert app.get("vega_lite_chart") or app.get("arrow_vega_lite_chart")
        assert any("schema.sql:1" in text.value for text in app.text)
        assert any(text.value == "Evidence 0 · /findings/0/evidence/0" for text in app.text)
        assert any("A drop or rename can cause this." in item.value for item in app.caption)
        assert any("Hop 1" in expander.label for expander in app.expander)
    if case in {"ambiguous", "oracle"}:
        assert len(detail.gates.in_scope) == 1
        assert any("baseline diagnostics" in expander.label for expander in app.expander)
        assert any("/diagnostics/0" in text.value for text in app.text)


@pytest.mark.parametrize(
    ("case", "citation", "expected"),
    [
        ("breaking", "/findings/0/evidence/1", "Evidence 1 · /findings/0/evidence/1"),
        ("ambiguous", "/diagnostics/0", "/diagnostics/0 · link.ambiguous · unknown"),
    ],
)
def test_dashboard_inspects_grounded_citations(case, citation, expected, monkeypatch, tmp_path):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("IMPACTANALYSER_STORE_DIR", str(tmp_path))
    monkeypatch.setenv("IMPACTANALYSER_REPOSITORY_ROOT", str(tmp_path))
    app = testing.AppTest.from_file(str(DASHBOARD), default_timeout=25).run()
    app.radio[0].set_value("Load report").run()
    app.session_state["active_report"] = _detail(case)
    app.run()

    inspector = next(item for item in app.expander if item.label == "Inspect a citation")
    selector = next(item for item in inspector.selectbox if item.label == "Report citation")
    selector.select(citation).run()

    assert not app.exception
    inspector = next(item for item in app.expander if item.label == "Inspect a citation")
    assert any(item.value == expected for item in inspector.text)
    if case == "breaking":
        assert not any(item.value.startswith("Evidence 0 ·") for item in inspector.text)
