"""Build local source observations with consistent, bounded evidence."""

from dataclasses import dataclass, field

from impactanalyser.core.models import (
    AdapterResult,
    Certainty,
    DependencyEdge,
    DependencyNode,
    EvidenceRecord,
    SymbolReference,
    UnknownBoundary,
)


@dataclass
class Observations:
    adapter: str
    file: str
    source: str
    nodes: dict[str, DependencyNode] = field(default_factory=dict)
    edges: list[DependencyEdge] = field(default_factory=list)
    references: list[SymbolReference] = field(default_factory=list)
    boundaries: list[UnknownBoundary] = field(default_factory=list)
    lines: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.lines = self.source.splitlines()

    def evidence(self, line: int, rule: str, certainty: Certainty) -> list[EvidenceRecord]:
        return [
            EvidenceRecord(
                adapter=self.adapter,
                file=self.file,
                line=line,
                rule_id=rule,
                certainty=certainty,
                snippet=self.lines[line - 1][:500] if line <= len(self.lines) else "",
            )
        ]

    def node(
        self,
        identity: str,
        name: str,
        kind: str,
        line: int,
        rule: str,
        **metadata: object,
    ) -> str:
        evidence = self.evidence(line, rule, Certainty.CONFIRMED)
        if identity in self.nodes:
            self.nodes[identity].evidence.extend(evidence)
        else:
            self.nodes[identity] = DependencyNode(
                id=identity,
                name=name,
                node_type=kind,
                source_file=self.file,
                source_line=line,
                evidence=evidence,
                metadata=metadata,
            )
        return identity

    def link(self, source: str, target: str, kind: str, line: int, rule: str) -> None:
        self.edges.append(
            DependencyEdge(
                source_id=source,
                target_id=target,
                relationship=kind,
                confidence=1,
                certainty=Certainty.CONFIRMED,
                evidence=self.evidence(line, rule, Certainty.CONFIRMED),
            )
        )

    def reference(
        self,
        owner: str,
        symbol: str,
        kind: str,
        line: int,
        rule: str,
        namespace: str | None = None,
        *,
        qualifier: str | None = None,
        certainty: Certainty = Certainty.INFERRED,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self.references.append(
            SymbolReference(
                source_id=owner,
                symbol=symbol,
                expected_types=[kind],
                namespace_hint=namespace,
                qualifier=qualifier,
                confidence=1 if certainty == Certainty.CONFIRMED else 0.5,
                certainty=certainty,
                evidence=self.evidence(line, rule, certainty),
                metadata=metadata or {},
            )
        )

    def unknown(self, line: int, rule: str, reason: str) -> None:
        self.boundaries.append(
            UnknownBoundary(
                reason=reason,
                evidence=self.evidence(line, rule, Certainty.UNKNOWN),
            )
        )

    def result(self) -> AdapterResult:
        return AdapterResult(
            nodes=list(self.nodes.values()),
            edges=self.edges,
            references=self.references,
            boundaries=self.boundaries,
        )
