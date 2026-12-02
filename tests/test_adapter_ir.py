import pytest
from pydantic import ValidationError

from impactanalyser.core.identifiers import oracle_column_id, postgres_column_id
from impactanalyser.core.models import (
    AdapterResult,
    Certainty,
    DependencyEdge,
    DependencyNode,
    EvidenceRecord,
    SymbolReference,
    UnknownBoundary,
)


@pytest.mark.parametrize(
    ("identifier", "folded", "quoted"),
    [
        (
            postgres_column_id,
            "pg://app/orders/column/externalrefid",
            "pg://App/Orders/column/ExternalRefId",
        ),
        (
            oracle_column_id,
            "oracle://APP/ORDERS/column/EXTERNALREFID",
            "oracle://App/Orders/column/ExternalRefId",
        ),
    ],
)
def test_column_identity(identifier, folded, quoted):
    assert identifier("App", "Orders", "ExternalRefId") == folded
    assert identifier("App", "Orders", "ExternalRefId", quoted=(True, True, True)) == quoted


def test_adapter_result_round_trip_and_source_bounds():
    evidence = EvidenceRecord(
        file="test.py",
        line=1,
        snippet="import demo",
        rule_id="import",
        adapter="python",
        certainty=Certainty.CONFIRMED,
    )
    model = AdapterResult(
        nodes=[
            DependencyNode(
                id="py://test:module",
                name="test",
                node_type="module",
                source_file="test.py",
                evidence=[evidence],
            )
        ],
        edges=[
            DependencyEdge(
                source_id="py://test:module",
                target_id="py://test:module",
                relationship="local",
                certainty=Certainty.CONFIRMED,
                confidence=1,
                evidence=[evidence],
            )
        ],
        references=[
            SymbolReference(
                source_id="py://test:module",
                symbol="demo",
                evidence=[evidence],
                confidence=0.5,
            )
        ],
        boundaries=[
            UnknownBoundary(
                reason="dynamic",
                evidence=[evidence.model_copy(update={"certainty": Certainty.UNKNOWN})],
            )
        ],
    )
    assert AdapterResult.model_validate_json(model.model_dump_json()) == model
    with pytest.raises(ValidationError, match="duplicate canonical nodes"):
        AdapterResult(nodes=model.nodes * 2)
    with pytest.raises(ValidationError, match="certainty exceeds"):
        AdapterResult(
            nodes=model.nodes,
            edges=[model.edges[0].model_copy(update={"evidence": model.boundaries[0].evidence})],
        )
    with pytest.raises(ValidationError):
        EvidenceRecord(file="test.py", line=0, rule_id="import")
    with pytest.raises(ValidationError, match="complete source evidence"):
        AdapterResult(nodes=[model.nodes[0].model_copy(update={"evidence": []})])
    with pytest.raises(ValidationError):
        AdapterResult.model_validate({"schema_version": "99"})
