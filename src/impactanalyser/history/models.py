"""Historical observations, separate from source dependency evidence."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HistoryRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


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
    head_sha: str
    branch: str | None
    comparison_policy: Literal["unique_merge_base"] = "unique_merge_base"


class FileDelta(HistoryRecord):
    evidence_kind: Literal["history"] = "history"
    parent: str | None
    child: str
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
