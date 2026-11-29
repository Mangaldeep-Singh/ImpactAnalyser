"""Dependency graph operations."""

import networkx as nx

from impactanalyser.core.models import DependencyEdge, DependencyNode


class DependencyGraph:
    def __init__(self) -> None:
        self._graph = nx.MultiDiGraph()

    def add_node(self, node: DependencyNode) -> None:
        self._graph.add_node(node.id, **node.model_dump())

    def add_edge(self, edge: DependencyEdge) -> None:
        if edge.source_id not in self._graph or edge.target_id not in self._graph:
            raise ValueError("Both dependency nodes must exist before adding an edge")
        self._graph.add_edge(edge.source_id, edge.target_id, **edge.model_dump())

    def impacted_by(self, node_id: str) -> list[dict[str, object]]:
        if node_id not in self._graph:
            return []
        descendants = nx.descendants(self._graph, node_id)
        return [self._graph.nodes[item] for item in sorted(descendants)]

    def to_dict(self) -> dict[str, object]:
        return nx.node_link_data(self._graph, edges="edges")
