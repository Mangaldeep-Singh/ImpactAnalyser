"""Canonical, evidence-backed intermediate representation shared by adapters."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Certainty(StrEnum):
    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class EvidenceRecord(BaseModel):
    """A traceable observation supporting a node, edge, or finding."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1)
    line: int | None = Field(default=None, ge=1)
    snippet: str | None = None
    rule_id: str = Field(min_length=1)
    adapter: str | None = Field(default=None, min_length=1)
    certainty: Certainty | None = None


class DependencyNode(BaseModel):
    """A symbol/resource with a stable, adapter-owned canonical identifier."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Canonical URI-like identifier; never a display name")
    name: str
    node_type: str
    source_file: str
    source_line: int | None = Field(default=None, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    evidence: list[EvidenceRecord] = Field(default_factory=list)


class SymbolReference(BaseModel):
    """An unresolved symbolic reference emitted by an adapter for the linker."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    symbol: str
    expected_types: list[str] = Field(default_factory=list)
    namespace_hint: str | None = None
    qualifier: str | None = None
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    certainty: Certainty = Certainty.INFERRED
    confidence: float = Field(ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DependencyEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    target_id: str
    relationship: str
    certainty: Certainty
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[EvidenceRecord] = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UnknownBoundary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1)
    certainty: Literal[Certainty.UNKNOWN] = Certainty.UNKNOWN
    evidence: list[EvidenceRecord] = Field(min_length=1)


class AdapterResult(BaseModel):
    """Versioned source IR. Standalone legacy records retain their original defaults."""

    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    nodes: list[DependencyNode] = Field(default_factory=list)
    edges: list[DependencyEdge] = Field(default_factory=list)
    references: list[SymbolReference] = Field(default_factory=list)
    boundaries: list[UnknownBoundary] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_evidence(self) -> "AdapterResult":
        records: list[DependencyNode | DependencyEdge | SymbolReference | UnknownBoundary] = [
            *self.nodes,
            *self.edges,
            *self.references,
            *self.boundaries,
        ]
        for record in records:
            if not record.evidence or any(
                item.line is None
                or item.snippet is None
                or item.adapter is None
                or item.certainty is None
                for item in record.evidence
            ):
                raise ValueError("Adapter records require complete source evidence")
            if isinstance(record, UnknownBoundary) and any(
                item.certainty != Certainty.UNKNOWN for item in record.evidence
            ):
                raise ValueError("Unknown boundaries require unknown evidence certainty")
            if isinstance(record, (DependencyEdge, SymbolReference)):
                order = {Certainty.UNKNOWN: 0, Certainty.INFERRED: 1, Certainty.CONFIRMED: 2}
                if not any(
                    item.certainty is not None and order[item.certainty] >= order[record.certainty]
                    for item in record.evidence
                ):
                    raise ValueError("Claim certainty exceeds its source evidence")
        local = {node.id for node in self.nodes}
        if len(local) != len(self.nodes):
            raise ValueError("Adapter result contains duplicate canonical nodes")
        if any(edge.source_id not in local or edge.target_id not in local for edge in self.edges):
            raise ValueError("Adapter edges must connect local nodes")
        if any(ref.source_id not in local for ref in self.references):
            raise ValueError("Adapter references require a local source")
        return self


class AnalysisFinding(BaseModel):
    rule_id: str
    title: str
    severity: str
    message: str
    certainty: Certainty
    source_file: str
    source_line: int | None = Field(default=None, ge=1)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    recommendation: str | None = None


class InventoryFile(BaseModel):
    path: str
    file_type: str
    size_bytes: int
    migration: str | None = None
    symbols: list[DependencyNode] = Field(default_factory=list)


class SkippedFile(BaseModel):
    path: str
    reason: str


class ParseFailure(BaseModel):
    path: str
    parser: str
    error_type: str
    message: str
    line: int | None = None


class InventoryReport(BaseModel):
    """Versioned, deterministic JSON contract for repository inventory output."""

    schema_version: Literal["1.0"] = "1.0"
    repository_root: str
    files: list[InventoryFile] = Field(default_factory=list)
    parse_failures: list[ParseFailure] = Field(default_factory=list)
    skipped_files: list[SkippedFile] = Field(default_factory=list)
