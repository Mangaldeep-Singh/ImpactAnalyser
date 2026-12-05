"""Dependency graph operations over consumer-to-target edges."""

from collections.abc import Callable
from heapq import heappop, heappush
from itertools import count

import networkx as nx

from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode

_STRENGTH = {Certainty.CONFIRMED: 0, Certainty.INFERRED: 1, Certainty.UNKNOWN: 2}


class DependencyGraph:
    def __init__(self) -> None:
        self._graph = nx.MultiDiGraph()

    def add_node(self, node: DependencyNode) -> None:
        self._graph.add_node(node.id, **node.model_dump())

    def add_edge(self, edge: DependencyEdge) -> None:
        if edge.source_id not in self._graph or edge.target_id not in self._graph:
            raise ValueError("Both dependency nodes must exist before adding an edge")
        self._graph.add_edge(edge.source_id, edge.target_id, **edge.model_dump())

    def impact_paths(
        self,
        node_id: str,
        *,
        first_hop: Callable[[DependencyEdge], Certainty | None] | None = None,
        excluded_source: str | None = None,
    ) -> dict[str, tuple[DependencyEdge, ...]]:
        """Return one strongest evidenced path per consumer, nearest hop first.

        Minimax traversal settles each node once. Queue ties favor shorter
        candidates among the paths explored, followed by deterministic edge order.
        Paths never revisit a settled node.
        An optional first-hop assessment filters candidates and caps their initial rank.
        """
        if node_id not in self._graph:
            return {}
        serial = count()
        queue: list[tuple[int, int, int, str, tuple[DependencyEdge, ...]]] = [
            (0, 0, next(serial), node_id, ())
        ]
        paths: dict[str, tuple[DependencyEdge, ...]] = {}
        while queue:
            weakness, length, _, target, path = heappop(queue)
            if target in paths:
                continue
            paths[target] = path
            incoming = [
                DependencyEdge.model_validate(data)
                for _, _, data in self._graph.in_edges(target, data=True)
            ]
            for edge in sorted(incoming, key=lambda e: e.model_dump_json()):
                if edge.source_id in paths or edge.source_id == excluded_source:
                    continue
                rank = max(weakness, _STRENGTH[edge.certainty])
                if not path and first_hop is not None:
                    assessment = first_hop(edge)
                    if assessment is None:
                        continue
                    rank = max(rank, _STRENGTH[assessment])
                heappush(queue, (rank, length + 1, next(serial), edge.source_id, (*path, edge)))
        del paths[node_id]
        return paths

    def impacted_by(self, node_id: str) -> list[dict[str, object]]:
        return [self._graph.nodes[item] for item in sorted(self.impact_paths(node_id))]

    def to_dict(self) -> dict[str, object]:
        return nx.node_link_data(self._graph, edges="edges")
