"""Canonical, evidence-backed intermediate representation shared by adapters."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Certainty(StrEnum):
    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class EvidenceRecord(BaseModel):
    """A traceable observation supporting a node, edge, or finding."""

    model_config = ConfigDict(extra="forbid")

    file: str
    line: int | None = Field(default=None, ge=1)
    snippet: str | None = None
    rule_id: str


class DependencyNode(BaseModel):
    """A symbol/resource with a stable, adapter-owned canonical identifier."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Canonical URI-like identifier; never a display name")
    name: str
    node_type: str
    source_file: str
    source_line: int | None = Field(default=None, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SymbolReference(BaseModel):
    """An unresolved symbolic reference emitted by an adapter for the linker."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    symbol: str
    expected_types: list[str] = Field(default_factory=list)
    namespace_hint: str | None = None
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    certainty: Certainty = Certainty.INFERRED
    confidence: float = Field(ge=0.0, le=1.0)


class DependencyEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    target_id: str
    relationship: str
    certainty: Certainty
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[EvidenceRecord] = Field(min_length=1)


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
