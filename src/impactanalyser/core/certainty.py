"""Conservative certainty propagation for dependency paths."""

from impactanalyser.core.models import Certainty, DependencyEdge

_ORDER = {Certainty.CONFIRMED: 0, Certainty.INFERRED: 1, Certainty.UNKNOWN: 2}


def path_certainty(edges: list[DependencyEdge]) -> Certainty:
    if not edges:
        return Certainty.UNKNOWN
    return max((edge.certainty for edge in edges), key=_ORDER.__getitem__)


def path_confidence(edges: list[DependencyEdge]) -> float:
    """Use the weakest hop as a conservative, auditable path confidence."""
    return min((edge.confidence for edge in edges), default=0.0)
