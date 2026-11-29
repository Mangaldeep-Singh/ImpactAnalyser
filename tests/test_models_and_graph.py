from impactanalyser.core.graph import DependencyGraph
from impactanalyser.core.models import (
    Certainty,
    DependencyEdge,
    DependencyNode,
    EvidenceRecord,
)


def _edge(source: str, target: str, file: str) -> DependencyEdge:
    return DependencyEdge(
        source_id=source,
        target_id=target,
        relationship="references",
        certainty=Certainty.CONFIRMED,
        confidence=1.0,
        evidence=[EvidenceRecord(file=file, line=1, snippet="reference", rule_id="TEST001")],
    )


def test_graph_returns_downstream_impacted_nodes() -> None:
    graph = DependencyGraph()
    database = DependencyNode(
        id="pg://public/customer/column/id", name="id", node_type="column", source_file="schema.sql"
    )
    repository = DependencyNode(
        id="py://app.repo:CustomerRepo.get", name="get", node_type="function", source_file="repo.py"
    )
    endpoint = DependencyNode(
        id="api://GET:/customers/{id}",
        name="GET /customers/{id}",
        node_type="endpoint",
        source_file="api.py",
    )
    graph.add_node(database)
    graph.add_node(repository)
    graph.add_node(endpoint)
    graph.add_edge(_edge(database.id, repository.id, "repo.py"))
    graph.add_edge(_edge(repository.id, endpoint.id, "api.py"))

    impacted = graph.impacted_by(database.id)
    assert [item["id"] for item in impacted] == [endpoint.id, repository.id]
