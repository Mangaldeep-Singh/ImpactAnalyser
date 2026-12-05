"""Witness changed static writes and their surviving read and call chains."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from impactanalyser.core.certainty import path_certainty, path_confidence
from impactanalyser.core.graph import DependencyGraph
from impactanalyser.core.models import DependencyEdge, DependencyNode
from impactanalyser.history.snapshot import SourceSnapshot


def _reading(edge: DependencyEdge) -> bool:
    return (
        edge.metadata.get("access") == "read"
        or edge.relationship == "calls"
        or edge.evidence[0].rule_id == "oracle.synonym"
    )


def _key(node: DependencyNode, renames: dict[str, str]) -> tuple[str, str]:
    return (
        str(node.metadata.get("statement_digest", node.metadata["canonical_id"])),
        renames.get(node.source_file, node.source_file),
    )


def _changes(
    base: SourceSnapshot, head: SourceSnapshot, renames: dict[str, str]
) -> Iterator[DependencyEdge]:
    def key(
        edge: DependencyEdge, nodes: dict[str, DependencyNode], paths: dict[str, str]
    ) -> tuple[object, ...]:
        writer = nodes[edge.source_id]
        symbol, file = _key(writer, paths)
        return (
            "" if writer.node_type == "sql_statement" else symbol,
            file,
            _key(nodes[edge.target_id], paths),
            edge.metadata["operation"],
            edge.metadata["fingerprint"],
        )

    old = {node.id: node for node in base.linked.nodes}
    new = {node.id: node for node in head.linked.nodes}
    existing = Counter(
        key(edge, old, renames)
        for edge in base.linked.edges
        if edge.metadata.get("access") == "write"
    )
    for edge in head.linked.edges:
        if edge.metadata.get("access") != "write":
            continue
        identity = key(edge, new, {})
        if existing[identity]:
            existing[identity] -= 1
        else:
            yield edge


@dataclass(frozen=True)
class WriteImpact:
    writer: DependencyEdge
    path: tuple[DependencyEdge, ...]
    witness_pairs: tuple[tuple[DependencyEdge, DependencyEdge], ...]


def write_read_paths(
    base: SourceSnapshot,
    head: SourceSnapshot,
    renames: dict[str, str],
) -> Iterator[WriteImpact]:
    writes = list(_changes(base, head, renames))
    if not writes:
        return
    base_ids = {_key(node, renames): node.id for node in base.linked.nodes}
    head_ids = {node.id: base_ids.get(_key(node, {})) for node in head.linked.nodes}
    observations: dict[tuple[object, ...], list[DependencyEdge]] = defaultdict(list)
    for edge in head.linked.edges:
        if _reading(edge):
            observations[
                (
                    head_ids[edge.source_id],
                    head_ids[edge.target_id],
                    edge.relationship,
                    edge.metadata.get("access"),
                )
            ].append(edge)

    graph = DependencyGraph()
    for node in base.linked.nodes:
        graph.add_node(node)
    witnesses = {}
    for edge in base.linked.edges:
        if not _reading(edge):
            continue
        identity = (
            edge.source_id,
            edge.target_id,
            edge.relationship,
            edge.metadata.get("access"),
        )
        old_file = edge.evidence[0].file
        for new in observations.get(identity, ()):
            if new.evidence[0].file != renames.get(old_file, old_file):
                continue
            pair = [edge, new]
            joint = edge.model_copy(
                update={
                    "certainty": path_certainty(pair),
                    "confidence": path_confidence(pair),
                    "evidence": edge.evidence + new.evidence,
                }
            )
            graph.add_edge(joint)
            witnesses[joint.model_dump_json()] = edge, new
    paths: dict[tuple[str, str | None], dict[str, tuple[DependencyEdge, ...]]] = {}
    seen = set()
    for writer in writes:
        target_id = head_ids[writer.target_id]
        if not target_id:
            continue
        writer_base_id = head_ids[writer.source_id]
        path_key = target_id, writer_base_id
        if path_key not in paths:
            # Exclude the writer before selecting a path, so its callers can have
            # a separate, valid path through an independent reader.
            paths[path_key] = graph.impact_paths(target_id, excluded_source=writer_base_id)
        for consumer, path in sorted(paths[path_key].items()):
            if not any(hop.metadata.get("access") == "read" for hop in path):
                continue
            identity = (target_id, consumer, writer.source_id, writer.metadata["fingerprint"])
            if identity in seen:
                continue
            seen.add(identity)
            yield WriteImpact(writer, path, tuple(witnesses[hop.model_dump_json()] for hop in path))
