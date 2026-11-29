from impactanalyser.core.models import Certainty, DependencyNode, EvidenceRecord, SymbolReference
from impactanalyser.linking.resolver import resolve_symbols


def test_linker_resolves_one_exact_symbol_candidate() -> None:
    source = DependencyNode(
        id="py://app.service:run", name="run", node_type="function", source_file="service.py"
    )
    target = DependencyNode(
        id="oracle://HR/PKG_CUSTOMER/GET_CUSTOMER",
        name="GET_CUSTOMER",
        node_type="procedure",
        source_file="pkg_customer.pkb",
    )
    reference = SymbolReference(
        source_id=source.id,
        symbol="GET_CUSTOMER",
        expected_types=["procedure"],
        evidence=[
            EvidenceRecord(
                file="service.py", line=8, snippet="call GET_CUSTOMER", rule_id="LINK001"
            )
        ],
        certainty=Certainty.INFERRED,
        confidence=0.65,
    )
    result = resolve_symbols([source, target], [reference])
    assert len(result.edges) == 1
    assert result.edges[0].target_id == target.id
    assert result.edges[0].certainty == Certainty.INFERRED
    assert not result.unresolved


def test_linker_keeps_ambiguous_symbol_unresolved() -> None:
    source = DependencyNode(
        id="py://app.service:run", name="run", node_type="function", source_file="service.py"
    )
    first = DependencyNode(
        id="oracle://HR/PKG_A/GET_CUSTOMER",
        name="GET_CUSTOMER",
        node_type="procedure",
        source_file="a.pkb",
    )
    second = DependencyNode(
        id="oracle://HR/PKG_B/GET_CUSTOMER",
        name="GET_CUSTOMER",
        node_type="procedure",
        source_file="b.pkb",
    )
    reference = SymbolReference(
        source_id=source.id, symbol="GET_CUSTOMER", expected_types=["procedure"], confidence=0.65
    )
    result = resolve_symbols([source, first, second], [reference])
    assert not result.edges
    assert result.unresolved == (reference,)
