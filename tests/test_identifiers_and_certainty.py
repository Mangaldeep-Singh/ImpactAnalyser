from impactanalyser.core.certainty import path_certainty, path_confidence
from impactanalyser.core.identifiers import (
    api_operation_id,
    oracle_object_id,
    postgres_object_id,
    python_symbol_id,
)
from impactanalyser.core.models import Certainty, DependencyEdge, EvidenceRecord


def test_dialect_identifiers_fold_unquoted_names_correctly() -> None:
    assert oracle_object_id("hr", "employees") == "oracle://HR/EMPLOYEES/table"
    assert postgres_object_id("Public", "Customers") == "pg://public/customers/table"
    assert python_symbol_id("app.repo", "CustomerRepo.get") == "py://app.repo:CustomerRepo.get"
    assert api_operation_id("get", "/customers/{id}") == "api://GET:/customers/{id}"


def test_path_certainty_uses_weakest_hop() -> None:
    evidence = [EvidenceRecord(file="x.py", line=1, rule_id="T")]
    edges = [
        DependencyEdge(
            source_id="a",
            target_id="b",
            relationship="r",
            certainty=Certainty.CONFIRMED,
            confidence=1.0,
            evidence=evidence,
        ),
        DependencyEdge(
            source_id="b",
            target_id="c",
            relationship="r",
            certainty=Certainty.INFERRED,
            confidence=0.65,
            evidence=evidence,
        ),
    ]
    assert path_certainty(edges) == Certainty.INFERRED
    assert path_confidence(edges) == 0.65
