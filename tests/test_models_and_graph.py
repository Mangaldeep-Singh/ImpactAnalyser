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
    graph.add_edge(_edge(repository.id, database.id, "repo.py"))
    graph.add_edge(_edge(endpoint.id, repository.id, "api.py"))

    impacted = graph.impacted_by(database.id)
    assert [item["id"] for item in impacted] == [endpoint.id, repository.id]


def test_reverse_paths_choose_one_evidenced_route_with_weakest_hop():
    from impactanalyser.core.certainty import path_certainty

    graph = DependencyGraph()
    for name in "abcd":
        graph.add_node(DependencyNode(id=name, name=name, node_type="test", source_file="test"))
    for source, target, certainty in [
        ("b", "a", Certainty.INFERRED),
        ("b", "a", Certainty.UNKNOWN),
        ("c", "b", Certainty.CONFIRMED),
        ("d", "c", Certainty.UNKNOWN),
        ("a", "c", Certainty.CONFIRMED),
    ]:
        graph.add_edge(_edge(source, target, "test").model_copy(update={"certainty": certainty}))
    paths = graph.impact_paths("a")
    assert {name: path_certainty(list(path)) for name, path in paths.items()} == {
        "b": Certainty.INFERRED,
        "c": Certainty.INFERRED,
        "d": Certainty.UNKNOWN,
    }
    assert [edge.source_id for edge in paths["d"]] == ["b", "c", "d"]
