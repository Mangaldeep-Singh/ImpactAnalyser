"""Audit models and scope rules shared by local release controls."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from impactanalyser.history.models import CompareReport, HistoryRecord

Decision = Literal["approved", "rejected"]
GateStatus = Literal["pending", "approved", "rejected", "stale"]
GateId = Annotated[str, StringConstraints(pattern=r"^/(diagnostics|findings)/[0-9]+$")]


class SignoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    gate_id: GateId
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    decision: Decision
    rationale: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    ticket_ref: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] | None = None


class Signoff(HistoryRecord):
    sequence: int
    report_id: UUID
    repository_id: str
    merge_base_sha: str
    head_sha: str
    gate_id: GateId
    reviewer: str
    decision: Decision
    rationale: str
    ticket_ref: str | None
    created_at: datetime


class GateReview(HistoryRecord):
    gate_id: GateId
    status: GateStatus


class SignoffLedger(HistoryRecord):
    report_id: UUID
    current: bool
    gates: list[GateReview]
    audit: list[Signoff]


def scope_paths(report: CompareReport) -> set[str]:
    paths = {
        path for delta in report.files for path in (delta.old_path, delta.new_path) if path
    }
    paths.update(e.file for finding in report.findings for e in finding.evidence)
    paths.update(item.file for item in report.safe_additions)
    if report.graph:
        paths.update(node.file for node in report.graph.nodes)
    return paths


def in_scope_gate(report: CompareReport, pointer: str | None, paths: set[str]) -> bool:
    if pointer is None:
        return False
    if pointer.startswith("/diagnostics/"):
        return report.diagnostics[int(pointer.rsplit("/", 1)[1])].file in paths
    return True
