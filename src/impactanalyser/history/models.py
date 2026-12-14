"""Historical observations, separate from source dependency evidence."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from impactanalyser.core.models import Certainty, ParseFailure
from impactanalyser.core.sql_access import DmlOperation


class HistoryRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RepositoryRefs(HistoryRecord):
    current_branch: str | None
    head_sha: str | None
    default_base: str
    local_branches: tuple[str, ...]
    remote_branches: tuple[str, ...]
    tags: tuple[str, ...]
    local_branches_truncated: bool
    remote_branches_truncated: bool
    tags_truncated: bool
    non_utf8_refs_omitted: bool = False
    current_branch_non_utf8: bool = False


class Revision(HistoryRecord):
    evidence_kind: Literal["history"] = "history"
    sha: str
    tree: str
    parents: tuple[str, ...]
    author: str
    timestamp: int
    message: str
    merge: bool


class Comparison(HistoryRecord):
    requested_base: str
    requested_head: str
    base_tip_sha: str
    merge_base_sha: str
    head_sha: str | None
    branch: str | None
    comparison_policy: Literal["unique_merge_base", "explicit_base"] = "unique_merge_base"


class FileDelta(HistoryRecord):
    evidence_kind: Literal["history", "working_tree"] = "history"
    parent: str | None
    child: str | None
    kind: str
    old_path: str | None
    new_path: str | None
    old_blob: str | None
    new_blob: str | None
    similarity: int | None = None


class BlameLine(HistoryRecord):
    evidence_kind: Literal["history"] = "history"
    sha: str
    origin_path: str
    origin_line: int
    line: int
    boundary: bool


class Diagnostic(HistoryRecord):
    rule_id: str
    source_rule_id: str | None = None
    reason: str
    revision: Literal["base", "head"] | None = None
    file: str | None = None
    line: int | None = None
    snippet: str | None = None
    certainty: Literal["unknown"] = "unknown"


class SourceFindingEvidence(HistoryRecord):
    revision: Literal["base", "head"]
    file: str = Field(min_length=1)
    line: int = Field(ge=1)
    end_line: int | None = Field(default=None, ge=1)
    snippet: str
    rule_id: str = Field(min_length=1)
    adapter: str | None = Field(default=None, min_length=1)
    certainty: Certainty | None = None

    @model_validator(mode="after")
    def validate_span(self) -> "SourceFindingEvidence":
        if self.end_line is not None and self.end_line < self.line:
            raise ValueError("Evidence end line precedes its start")
        return self


FindingKind = Literal[
    "schema_change",
    "call_graph",
    "behavioral_body_change",
    "behavioral_write_to_read",
    "python_signature_break",
    "typescript_signature_break",
    "javascript_signature_break",
    "java_signature_break",
    "ml_training_serving_skew",
]


class WriteSource(HistoryRecord):
    writer_id: str = Field(min_length=1)
    operation: DmlOperation
    evidence: SourceFindingEvidence


class ImpactFinding(HistoryRecord):
    rule_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    consumer_id: str = Field(min_length=1)
    certainty: Certainty
    confidence: float = Field(ge=0, le=1)
    evidence: list[SourceFindingEvidence] = Field(min_length=2)
    finding_kind: FindingKind = "schema_change"
    writer: WriteSource | None = None

    @model_validator(mode="after")
    def validate_revisions(self) -> "ImpactFinding":
        if {item.revision for item in self.evidence} != {"base", "head"}:
            raise ValueError("Impact findings require evidence from both revisions")
        if self.finding_kind.startswith("behavioral_") and self.certainty == Certainty.CONFIRMED:
            raise ValueError("Behavioral findings cannot claim confirmed certainty")
        if self.finding_kind == "ml_training_serving_skew":
            if self.certainty == Certainty.CONFIRMED:
                raise ValueError("Training-serving skew cannot claim confirmed certainty")
            sides = {
                (item.revision, item.rule_id.rsplit(".", 1)[-1])
                for item in self.evidence
                if item.rule_id.startswith("ml_training_serving_skew.")
            }
            if len(sides) != 4 or sides != {
                (revision, role)
                for revision in ("base", "head")
                for role in ("training", "serving")
            }:
                raise ValueError("Skew requires both sides of the training and serving evidence")
        if self.finding_kind == "behavioral_write_to_read":
            if (
                self.writer is None
                or self.writer.evidence.revision != "head"
                or self.writer.evidence not in self.evidence
            ):
                raise ValueError("Write-to-read findings require grounded head write evidence")
        elif self.writer is not None:
            raise ValueError("Writer evidence is only valid on write-to-read findings")
        return self


class BlastNode(HistoryRecord):
    id: str
    name: str
    kind: str
    file: str
    line: int | None


class BlastEdge(HistoryRecord):
    id: str
    source_id: str
    target_id: str
    relationship: str
    certainty: Certainty
    evidence: list[SourceFindingEvidence]


class BlastPath(HistoryRecord):
    finding_id: str
    target_id: str
    consumer_id: str
    certainty: Certainty
    edge_ids: list[str]


class BlastRadius(HistoryRecord):
    nodes: list[BlastNode]
    edges: list[BlastEdge]
    paths: list[BlastPath]


class RevisionParseFailure(ParseFailure):
    model_config = ConfigDict(frozen=True, extra="forbid")

    revision: Literal["base", "head"]


class CompareReport(Comparison):
    schema_version: Literal["1.0"] = "1.0"
    evidence_kind: Literal["history"] = "history"
    report_id: UUID
    repository_id: str
    created_at: datetime
    coverage: Literal["complete", "partial"]
    findings: list[ImpactFinding]
    diagnostics: list[Diagnostic]
    files: list[FileDelta] = []
    safe_additions: list[SourceFindingEvidence] = []
    graph: BlastRadius | None = None
    parse_failures: list[RevisionParseFailure] = Field(default_factory=list)
    comparison_mode: Literal["committed", "working_tree"] = "committed"
    working_tree_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    preview_note: str | None = Field(default=None, max_length=200)

    @model_serializer(mode="wrap", when_used="json")
    def _serialize(self, handler: SerializerFunctionWrapHandler):
        payload = handler(self)
        if not self.parse_failures:
            payload.pop("parse_failures", None)
        if self.comparison_mode == "committed":
            payload.pop("comparison_mode", None)
            payload.pop("working_tree_digest", None)
            payload.pop("preview_note", None)
        return payload

    @model_validator(mode="after")
    def validate_graph(self) -> "CompareReport":
        preview = self.comparison_mode == "working_tree"
        if preview != (self.head_sha is None) or preview != (self.working_tree_digest is not None):
            raise ValueError("Comparison head and working-tree identity disagree")
        if preview != (self.comparison_policy == "explicit_base"):
            raise ValueError("Comparison policy and mode disagree")
        graph = self.graph
        if graph is None:
            return self
        node_ids = {node.id for node in graph.nodes}
        edges = {edge.id: edge for edge in graph.edges}
        if len(node_ids) != len(graph.nodes) or len(edges) != len(graph.edges):
            raise ValueError("Duplicate blast-radius identity")
        if any({edge.source_id, edge.target_id} - node_ids for edge in graph.edges):
            raise ValueError("Blast-radius edge has an unknown endpoint")
        findings = {f"/findings/{index}": finding for index, finding in enumerate(self.findings)}
        if (
            len(graph.paths) != len(findings)
            or {p.finding_id for p in graph.paths} != findings.keys()
        ):
            raise ValueError("Blast-radius paths must correspond to the findings")
        order = (Certainty.CONFIRMED, Certainty.INFERRED, Certainty.UNKNOWN)
        for path in graph.paths:
            finding = findings[path.finding_id]
            if (path.target_id, path.consumer_id, path.certainty) != (
                finding.target_id,
                finding.consumer_id,
                finding.certainty,
            ):
                raise ValueError("Blast-radius path does not match its finding")
            current = path.target_id
            visited = {current}
            for edge_id in path.edge_ids:
                edge = edges.get(edge_id)
                if edge is None or edge.target_id != current or edge.source_id in visited:
                    raise ValueError("Blast-radius path is disconnected")
                if order.index(edge.certainty) > order.index(path.certainty):
                    raise ValueError("Blast-radius path certainty exceeds a witnessed edge")
                current = edge.source_id
                visited.add(current)
            if not path.edge_ids or current != path.consumer_id:
                raise ValueError("Blast-radius path does not reach its consumer")
        return self

    def as_json(self, *, indent: int | None = None) -> str:
        excluded = {"evidence_kind"}
        if self.graph is None:
            excluded.add("graph")
        return self.model_dump_json(indent=indent, exclude=excluded)
