"""Resolve adapter-emitted symbolic references without coupling adapters."""

from dataclasses import dataclass

from impactanalyser.core.models import (
    Certainty,
    DependencyEdge,
    DependencyNode,
    SymbolReference,
)


@dataclass(frozen=True)
class LinkResult:
    edges: tuple[DependencyEdge, ...]
    unresolved: tuple[SymbolReference, ...]


def resolve_symbols(
    nodes: list[DependencyNode], references: list[SymbolReference]
) -> LinkResult:
    """Resolve only exact, unambiguous matches; leave all other refs unresolved."""
    by_name: dict[str, list[DependencyNode]] = {}
    by_id = {node.id: node for node in nodes}
    for node in nodes:
        by_name.setdefault(node.name.casefold(), []).append(node)

    edges: list[DependencyEdge] = []
    unresolved: list[SymbolReference] = []
    for reference in references:
        candidates = by_name.get(reference.symbol.casefold(), [])
        if reference.expected_types:
            candidates = [n for n in candidates if n.node_type in reference.expected_types]
        if reference.namespace_hint:
            candidates = [
                n for n in candidates
                if n.id.startswith(reference.namespace_hint)
            ]
        candidates = [n for n in candidates if n.id != reference.source_id]

        if len(candidates) != 1 or reference.source_id not in by_id:
            unresolved.append(reference)
            continue

        certainty = reference.certainty
        edges.append(
            DependencyEdge(
                source_id=reference.source_id,
                target_id=candidates[0].id,
                relationship="references",
                certainty=certainty,
                confidence=reference.confidence,
                evidence=reference.evidence,
            )
        )
    return LinkResult(edges=tuple(edges), unresolved=tuple(unresolved))
