"""Pure report projections shared by the dashboard and its tests."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from math import cos, pi, sin
from pathlib import Path
from typing import Any

from impactanalyser.api.service import ReportDetail
from impactanalyser.core.models import Certainty
from impactanalyser.history.models import BlastEdge, CompareReport, ImpactFinding
from impactanalyser.inventory import migration
from impactanalyser.languages.registry import REGISTRY

CERTAINTY_COLORS = ["#0f766e", "#a75209", "#7c3aed"]
_CERTAINTY = [item.value for item in Certainty]


@dataclass(frozen=True)
class Summary:
    confirmed: int
    inferred: int
    behavioral: int
    changed_scope_unknowns: int
    baseline_diagnostics: int
    additions: int
    verification: str


def summary(detail: ReportDetail) -> Summary:
    report = detail.report
    return Summary(
        confirmed=sum(f.certainty == Certainty.CONFIRMED for f in report.findings),
        inferred=sum(f.certainty == Certainty.INFERRED for f in report.findings),
        behavioral=sum(f.finding_kind.startswith("behavioral_") for f in report.findings),
        changed_scope_unknowns=sum(item.diagnostic is not None for item in detail.gates.in_scope)
        + sum(f.certainty == Certainty.UNKNOWN for f in report.findings),
        baseline_diagnostics=sum(item.diagnostic is not None for item in detail.gates.baseline),
        additions=len(report.safe_additions),
        verification=detail.verification.status.replace("_", " ")
        if detail.verification
        else "Not requested",
    )


@dataclass(frozen=True)
class ImpactRow:
    finding_id: str
    finding: ImpactFinding
    file: str
    hops: tuple[BlastEdge, ...]
    language: str
    layer: str


def _consumer_family(finding: ImpactFinding, file: str) -> tuple[str, str]:
    filename = file.partition("#cell-")[0]
    source = Path(filename)
    evidence = [item for item in finding.evidence if item.file.partition("#cell-")[0] == filename]
    adapters = {item.adapter for item in evidence}
    identity = finding.consumer_id
    candidates = (
        ("notebook", source.suffix.lower() == ".ipynb"),
        ("dbt", identity.startswith("ml://dbt-model/") or "dbt" in adapters),
        ("ml_config", identity.startswith("ml://config/") or "ml_config" in adapters),
        ("feature_store", any(
            item.rule_id in {"ml.feature", "ml.feature_view", "ml.database_source"}
            for item in evidence
        )),
        ("migrations", migration(source, "") is not None),
        ("python", source.suffix.lower() == ".py"),
        ("typescript", identity.startswith("ts://") or "typescript" in adapters),
        ("javascript", identity.startswith("js://") or "javascript" in adapters),
        ("java", source.suffix.lower() == ".java" or identity.startswith("java://")),
        ("openapi", "openapi" in adapters or identity.startswith("api://")),
        ("mysql", "mysql" in adapters or identity.startswith("mysql://")),
        ("tsql", "tsql" in adapters or identity.startswith("tsql://")),
        ("oracle_plsql", "oracle" in adapters or identity.startswith("oracle://")),
        ("postgresql", "postgres" in adapters or identity.startswith("pg://")),
    )
    language = next((key for key, observed in candidates if observed), "")
    if (
        identity.startswith("ml://")
        or finding.finding_kind == "ml_training_serving_skew"
        or any(item.rule_id.startswith("ml.") for item in evidence)
    ):
        return language, "ml"
    if identity.startswith("api://"):
        return language, "api"
    return language, REGISTRY[language].layer if language else ""


def impacts(report: CompareReport) -> list[ImpactRow]:
    graph = report.graph
    nodes = {node.id: node for node in graph.nodes} if graph else {}
    edges = {edge.id: edge for edge in graph.edges} if graph else {}
    paths = {path.finding_id: path for path in graph.paths} if graph else {}
    rows = []
    for index, finding in enumerate(report.findings):
        finding_id = f"/findings/{index}"
        consumer = nodes.get(finding.consumer_id)
        source = next(e.file for e in reversed(finding.evidence) if e.revision == "head")
        path = paths.get(finding_id)
        file = consumer.file if consumer else source
        language, layer = _consumer_family(finding, file)
        rows.append(
            ImpactRow(
                finding_id,
                finding,
                file,
                tuple(edges[key] for key in path.edge_ids if key in edges) if path else (),
                language,
                layer,
            )
        )
    return rows


def filter_impacts(
    rows: list[ImpactRow], *, certainty: str = "", path: str = "", target: str = "",
    kind: str = "", language: str = "", layer: str = "",
) -> list[ImpactRow]:
    return [
        row
        for row in rows
        if (not certainty or row.finding.certainty == certainty)
        and path.casefold() in row.file.casefold()
        and (not target or row.finding.target_id == target)
        and (not kind or row.finding.finding_kind == kind)
        and (not language or row.language == language)
        and (not layer or row.layer == layer)
    ]


def blast_chart(
    report: CompareReport, target: str, *, finding_ids: Collection[str] | None = None,
) -> dict[str, Any] | None:
    """Draw one changed symbol at the origin and fan its witnessed consumers outward."""
    graph = report.graph
    if graph is None:
        return None
    paths = [
        path for path in graph.paths if path.target_id == target
        and (finding_ids is None or path.finding_id in finding_ids)
    ]
    edge_map = {edge.id: edge for edge in graph.edges}
    rings: dict[str, int] = {target: 0}
    certainty: dict[str, str] = {}
    terminal_certainty: dict[str, str] = {}
    seen: dict[str, BlastEdge] = {}
    for path in paths:
        terminal_certainty[path.consumer_id] = path.certainty.value
        strength = 0
        for distance, edge_id in enumerate(path.edge_ids, 1):
            edge = edge_map.get(edge_id)
            if edge is None:
                continue
            # Paths run from the changed target outward along incoming dependency edges.
            rings.setdefault(edge.target_id, distance - 1)
            rings[edge.source_id] = min(rings.get(edge.source_id, distance), distance)
            seen[edge.id] = edge
            strength = max(strength, _CERTAINTY.index(edge.certainty))
            previous = certainty.get(edge.source_id)
            if previous is None or strength < _CERTAINTY.index(previous):
                certainty[edge.source_id] = _CERTAINTY[strength]
    if not seen:
        return None

    by_ring: dict[int, list[str]] = defaultdict(list)
    for node_id, distance in sorted(rings.items()):
        by_ring[distance].append(node_id)
    coords = {
        node_id: (distance * cos(angle), distance * sin(angle))
        for distance, node_ids in by_ring.items()
        for index, node_id in enumerate(node_ids)
        for angle in [2 * pi * index / len(node_ids) + distance * pi / 7]
    }
    nodes = {node.id: node for node in graph.nodes}
    points = [
        {
            "x": x,
            "y": y,
            "symbol": node_id,
            "label": nodes[node_id].name if node_id in nodes else node_id,
            "file": nodes[node_id].file if node_id in nodes else "",
            "certainty": terminal_certainty.get(node_id, certainty.get(node_id, "changed target")),
        }
        for node_id, (x, y) in sorted(coords.items())
    ]
    segments = [
        {
            "x": coords[edge.target_id][0],
            "y": coords[edge.target_id][1],
            "x2": coords[edge.source_id][0],
            "y2": coords[edge.source_id][1],
            "certainty": edge.certainty.value,
            "relationship": edge.relationship,
        }
        for edge in seen.values()
    ]
    color = {
        "field": "certainty",
        "type": "nominal",
        "scale": {
            "domain": [*_CERTAINTY, "changed target"],
            "range": [*CERTAINTY_COLORS, "#34455d"],
        },
        "legend": {"title": None, "orient": "bottom"},
    }
    # Reserve plot space for labels above and to either side of the outer ring.
    xy = {
        field: {
            "field": field,
            "type": "quantitative",
            "axis": None,
            "scale": {"padding": padding},
        }
        for field, padding in (("x", 80), ("y", 28))
    }
    return {
        "height": 425,
        "layer": [
            {
                "data": {"values": segments},
                "mark": {"type": "rule", "strokeWidth": 2, "opacity": 0.72},
                "encoding": {
                    **xy,
                    "x2": {"field": "x2"},
                    "y2": {"field": "y2"},
                    "color": {**color, "legend": None},
                    "tooltip": [{"field": "relationship"}, {"field": "certainty"}],
                },
            },
            {
                "data": {"values": points},
                "params": [{"name": "zoom", "select": "interval", "bind": "scales"}],
                "mark": {"type": "circle", "size": 170, "opacity": 1},
                "encoding": {
                    **xy,
                    "color": color,
                    "tooltip": [{"field": field} for field in ("symbol", "file", "certainty")],
                },
            },
            {
                "data": {"values": points},
                "mark": {"type": "text", "dy": -13, "limit": 155, "fill": "currentColor"},
                "encoding": {**xy, "text": {"field": "label"}},
            },
        ],
        "resolve": {"scale": {"color": "independent"}},
        "config": {"view": {"stroke": None}},
    }
