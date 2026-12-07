"""Detect asymmetric static feature-contract changes in paired ML consumers."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Literal

from impactanalyser.core.models import Certainty, DependencyNode, EvidenceRecord
from impactanalyser.history.models import (
    BlastEdge,
    BlastNode,
    BlastPath,
    BlastRadius,
    ImpactFinding,
    SourceFindingEvidence,
)
from impactanalyser.history.snapshot import SourceSnapshot

_KIND: Literal["ml_training_serving_skew"] = "ml_training_serving_skew"
_FEATURE_RULES = {"ml.selected_column", "ml.uses_feature_list", "ml.list_column", "ml.feature_list"}
_TRANSFORM_WORDS = {"preprocess", "preprocessing", "normalize", "transform", "scale", "encode"}
Side = Literal["base", "head"]


@dataclass(frozen=True)
class _Artifact:
    node: DependencyNode
    facts: dict[tuple[str, str, str], EvidenceRecord]


def _words(value: str) -> set[str]:
    return set(re.split("[^a-z]+", value.lower()))


def _role(file: str) -> str:
    words = _words(file)
    training = bool(words & {"train", "training"})
    serving = bool(words & {"serve", "serving", "inference", "predict"})
    return "training" if training and not serving else "serving" if serving and not training else ""


def _stamps(source: str, lines: set[int]) -> dict[tuple[int, str], str]:
    """Capture static call/selection shape without depending on spelling of whitespace."""
    if not lines:
        return {}
    try:
        tree = ast.parse(source)
        statements = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.Call, ast.Subscript, ast.Assign, ast.AnnAssign))
            and node.lineno in lines
        ]
        by_line: dict[tuple[int, str], list[str]] = defaultdict(list)
        for node in statements:
            if isinstance(node, ast.Subscript):
                selection = node.slice
                if (
                    isinstance(node.value, ast.Attribute) and node.value.attr == "loc"
                    and isinstance(selection, ast.Tuple) and len(selection.elts) == 2
                ):
                    selection = selection.elts[1]
                by_line[node.lineno, "ml.selected_column"].append(ast.dump(selection))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                by_line[node.lineno, "ml.feature_list"].append(ast.dump(node.value))
            elif isinstance(node, ast.Call):
                args = [value for value in node.args if not isinstance(value, ast.Name)]
                by_line[node.lineno, "ml.preprocessing_call"].append(
                    repr([ast.dump(value) for value in (*args, *node.keywords)])
                )
        return {line: "|".join(sorted(nodes)) for line, nodes in by_line.items()}
    except (SyntaxError, RecursionError, ValueError):
        return {}


def _artifacts(
    snapshot: SourceSnapshot,
    retained: set[tuple[str, str]] | None = None,
) -> tuple[dict[str, _Artifact], set[tuple[str, str]]]:
    nodes = {node.id: node for node in snapshot.linked.nodes}
    modules = {
        node.source_file: node
        for node in nodes.values()
        if node.node_type == "module" and node.source_file.endswith((".py", ".ipynb"))
    }
    definitions: dict[str, list[tuple[str, str, EvidenceRecord]]] = defaultdict(list)
    shared: dict[str, set[str]] = defaultdict(set)
    feature_columns: dict[str, set[str]] = defaultdict(set)
    for result in snapshot.results:
        for ref in result.references:
            witness = ref.evidence[0]
            file = witness.file.partition("#cell-")[0]
            if witness.rule_id in _FEATURE_RULES and file in modules:
                definitions[file].append((witness.rule_id, ref.symbol, witness))
                if witness.rule_id == "ml.selected_column":
                    feature_columns[file].add(ref.symbol)
                if witness.rule_id == "ml.uses_feature_list":
                    shared[file].add(ref.symbol)
        for node in result.nodes:
            if node.node_type == "ml_feature_list" and node.source_file in modules:
                definitions[node.source_file].append(
                    ("ml.feature_list", node.name, node.evidence[0])
                )

    by_config: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for edge in snapshot.linked.edges:
        source, target = nodes[edge.source_id], nodes[edge.target_id]
        witness = edge.evidence[0]
        file = witness.file.partition("#cell-")[0]
        if witness.rule_id in {
            "ml.config_training_script",
            "ml.config_serving_script",
            "ml.config_serving_endpoint",
        }:
            category = "training" if witness.rule_id == "ml.config_training_script" else "serving"
            if target.source_file in modules:
                by_config[source.id][category].add(target.source_file)
            continue
        if (
            edge.relationship == "calls"
            and file in modules
            and _words(f"{target.source_file}.{target.name}") & _TRANSFORM_WORDS
        ):
            symbol = str(target.metadata.get("canonical_id", target.id))
            definitions[file].append(("ml.preprocessing_call", symbol, witness))
            if digest := target.metadata.get("body_digest"):
                definitions[file].append(
                    ("ml.preprocessing_body", f"{symbol}\0{digest}", target.evidence[0])
                )
            shared[file].add(symbol)

    pairs = {
        (next(iter(config["training"])), next(iter(config["serving"])))
        for config in by_config.values()
        if len(config["training"]) == len(config["serving"]) == 1
    }
    # Without a config, require both recognizable roles and common static features/helpers.
    role_candidates = [(file, _role(file)) for file in definitions]
    serving_files = [file for file, role in role_candidates if role == "serving"]
    for training, role in role_candidates:
        if role != "training" or any(pair[0] == training for pair in pairs):
            continue
        candidates = [
            serving
            for serving in serving_files
            if _project(training) == _project(serving)
            and (
                shared[training] & shared[serving]
                or bool(feature_columns[training])
                and feature_columns[training] == feature_columns[serving]
            )
        ]
        if len(candidates) == 1:
            pairs.add((training, candidates[0]))

    artifacts: dict[str, _Artifact] = {}
    for file in sorted({file for pair in pairs | (retained or set()) for file in pair}):
        if file not in modules:
            continue
        items = definitions[file]
        marks = _stamps(
            snapshot.sources.get(file, ""), {e.line or 1 for _, _, e in items if e.file == file}
        )
        facts = {
            (
                kind,
                symbol,
                marks.get((evidence.line or 1, kind), "") if evidence.file == file else "",
            ): evidence
            for kind, symbol, evidence in items
        }
        artifacts[file] = _Artifact(modules[file], facts)
    return artifacts, pairs


def _project(file: str) -> tuple[str, ...]:
    path = PurePosixPath(file)
    if path.parts[0] in {"apps", "services", "packages"}:
        return path.parts[:2]
    return tuple(part for part in path.parts[:-1] if not _role(part))


def _witness(evidence: EvidenceRecord, revision: Side, role: str) -> SourceFindingEvidence:
    return SourceFindingEvidence(
        revision=revision,
        file=evidence.file,
        line=evidence.line or 1,
        snippet=evidence.snippet or "",
        rule_id=f"{_KIND}.{role}",
        adapter=evidence.adapter,
        certainty=Certainty.INFERRED,
    )


def _side_evidence(
    before: _Artifact,
    after: _Artifact,
    role: str,
) -> tuple[SourceFindingEvidence, SourceFindingEvidence]:
    old_only = before.facts.keys() - after.facts.keys()
    new_only = after.facts.keys() - before.facts.keys()
    def select(artifact: _Artifact, changed: set[tuple[str, str, str]]) -> EvidenceRecord:
        ordered = [*sorted(changed), *sorted(artifact.facts.keys() - changed)]
        facts = [artifact.facts[key] for key in ordered]
        return next(
            (
                item for item in facts
                if item.file.partition("#cell-")[0] == artifact.node.source_file
            ),
            artifact.node.evidence[0],
        )

    return (
        _witness(select(before, old_only), "base", role),
        _witness(select(after, new_only), "head", role),
    )


def detect_ml_skew(
    base: SourceSnapshot,
    head: SourceSnapshot,
    findings: list[ImpactFinding],
    graph: BlastRadius | None,
) -> None:
    old, pairs = _artifacts(base)
    if not pairs:
        return
    new, _ = _artifacts(head, pairs)
    for training, serving in sorted(pairs):
        if training == serving or not all(
            file in old and file in new for file in (training, serving)
        ):
            continue
        train_delta = _delta(old[training], new[training])
        serve_delta = _delta(old[serving], new[serving])
        if train_delta == serve_delta:
            continue

        training_evidence = _side_evidence(old[training], new[training], "training")
        serving_evidence = _side_evidence(old[serving], new[serving], "serving")
        evidence = [
            training_evidence[0],
            serving_evidence[0],
            training_evidence[1],
            serving_evidence[1],
        ]
        for file, role in ((training, "training"), (serving, "serving")):
            observed: tuple[tuple[Side, _Artifact, _Artifact], ...] = (
                ("base", old[file], new[file]),
                ("head", new[file], old[file]),
            )
            for revision, current, other in observed:
                evidence.extend(
                    _witness(current.facts[key], revision, role)
                    for key in sorted(current.facts.keys() - other.facts.keys())
                    if key[0] == "ml.preprocessing_body"
                )
        tar, src = (training, serving) if any(train_delta) else (serving, training)
        target = old[tar].node
        consumer = old[src].node
        finding = ImpactFinding(
            rule_id=_KIND,
            finding_kind=_KIND,
            target_id=target.id,
            consumer_id=consumer.id,
            certainty=Certainty.INFERRED,
            confidence=0.5,
            evidence=evidence,
        )
        if graph is not None:
            edge_id = sha256(f"{_KIND}\0{target.id}\0{consumer.id}".encode()).hexdigest()
            graph.edges.append(
                BlastEdge(
                    id=edge_id,
                    source_id=consumer.id,
                    target_id=target.id,
                    relationship=_KIND,
                    certainty=finding.certainty,
                    evidence=evidence,
                )
            )
            present = {node.id for node in graph.nodes}
            graph.nodes.extend(
                BlastNode(
                    id=node.id,
                    name=node.name,
                    kind=node.node_type,
                    file=node.source_file,
                    line=node.source_line,
                )
                for node in (target, consumer)
                if node.id not in present
            )
            graph.paths.append(
                BlastPath(
                    finding_id=f"/findings/{len(findings)}",
                    target_id=target.id,
                    consumer_id=consumer.id,
                    certainty=finding.certainty,
                    edge_ids=[edge_id],
                )
            )
        findings.append(finding)


def _delta(
    before: _Artifact,
    after: _Artifact,
) -> tuple[set[tuple[str, str, str]], set[tuple[str, str, str]]]:
    return before.facts.keys() - after.facts.keys(), after.facts.keys() - before.facts.keys()
