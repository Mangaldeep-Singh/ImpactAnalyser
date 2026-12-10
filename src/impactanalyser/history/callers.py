"""Query source-backed caller chains at an immutable Git revision."""

from pathlib import Path
from urllib.parse import unquote

from impactanalyser.core.certainty import path_certainty
from impactanalyser.core.graph import DependencyGraph
from impactanalyser.core.identifiers import oracle_qualified_name
from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import HistoryRecord
from impactanalyser.history.snapshot import read_snapshot


class CallerPath(HistoryRecord):
    caller_id: str
    caller_canonical_id: str
    certainty: Certainty
    hops: tuple[DependencyEdge, ...]


class CallerReport(HistoryRecord):
    schema_version: str = "1.0"
    commit_sha: str
    target_id: str
    target_canonical_id: str
    direct_calls: tuple[DependencyEdge, ...]
    callers: tuple[CallerPath, ...]


def _canonical(node: DependencyNode) -> str:
    return str(node.metadata["canonical_id"])


def _qualified_name(node: DependencyNode) -> str:
    identity = unquote(_canonical(node).partition("://")[2])
    return identity if node.metadata.get("java_callable") else identity.replace(":", ".", 1)


def _select(nodes: tuple[DependencyNode, ...], symbol: str) -> DependencyNode:
    callables = [
        node for node in nodes
        if (node.id.startswith("py://") and node.node_type in {"function", "class"})
        or node.metadata.get("oracle_callable")
        or node.metadata.get("ecma_callable")
        or node.metadata.get("java_callable")
    ]
    exact = [node for node in callables if symbol in {node.id, _canonical(node)}]
    if not exact:
        exact = [
            node for node in callables
            if not node.metadata.get("oracle_callable")
            and symbol in {node.name, _qualified_name(node)}
        ]
    if not exact:
        name = oracle_qualified_name(symbol)
        exact = [
            node for node in callables
            if node.metadata.get("oracle_callable")
            and tuple(node.metadata["oracle_callable"]) == name
        ]
    bodies = [node for node in exact if "/package_body/" in node.id]
    if bodies:
        implemented = {tuple(node.metadata["oracle_callable"]) for node in bodies}
        exact = [
            node for node in exact
            if "/package/" not in node.id
            or tuple(node.metadata["oracle_callable"]) not in implemented
        ]
    if len(exact) != 1:
        if not exact:
            raise HistoryError(f"Callable not found: {symbol}")
        examples = ", ".join(node.id for node in exact[:5])
        raise HistoryError(f"Ambiguous callable: {symbol}. Choose an exact ID from {examples}")
    selected = exact[0]
    if len(selected.evidence) > 1:
        raise HistoryError(f"Ambiguous callable with multiple source declarations: {selected.id}")
    if "/package/" in selected.id:
        peers = [
            node for node in callables if "/package_body/" in node.id
            and node.metadata["oracle_callable"] == selected.metadata["oracle_callable"]
        ]
        if len(peers) == 1:
            return peers[0]
        if peers:
            raise HistoryError(f"Ambiguous Oracle implementation for {symbol}")
    return selected


def lookup_callers(repo: Path, symbol: str, ref: str = "HEAD") -> CallerReport:
    """Return one strongest path from the selected callable to every static caller."""
    return read_callers(GitReader(repo), symbol, ref)


def read_callers(reader: GitReader, symbol: str, ref: str) -> CallerReport:
    """Query a repository already validated by the service or CLI."""
    sha = reader.resolve(ref)
    linked = read_snapshot(reader, sha).linked
    target = _select(linked.nodes, symbol)
    graph = DependencyGraph()
    nodes = {node.id: node for node in linked.nodes}
    for node in linked.nodes:
        graph.add_node(node)
    for edge in linked.edges:
        if edge.relationship == "calls":
            graph.add_edge(edge)
    return CallerReport(
        commit_sha=sha,
        target_id=target.id,
        target_canonical_id=_canonical(target),
        direct_calls=tuple(
            edge for edge in linked.edges
            if edge.relationship == "calls" and edge.target_id == target.id
        ),
        callers=tuple(
            CallerPath(caller_id=caller, caller_canonical_id=_canonical(nodes[caller]),
                       certainty=path_certainty(list(path)), hops=path)
            for caller, path in sorted(graph.impact_paths(target.id).items())
        ),
    )
