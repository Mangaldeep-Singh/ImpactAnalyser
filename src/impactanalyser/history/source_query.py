"""Parent-relative observations derived from immutable, linked source snapshots."""

import json
import os
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Literal

from pydantic import Field

from impactanalyser.core.models import DependencyEdge, DependencyNode, EvidenceRecord
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import HistoryIndex
from impactanalyser.history.models import HistoryRecord, Revision
from impactanalyser.history.snapshot import read_snapshot

# Changing adapter, linker, coverage or event semantics requires a new generation.
_GENERATION = "linked-source-v4"


class Occurrence(HistoryRecord):
    revision: str
    blob: str
    canonical_id: str
    occurrence_id: str
    file: str
    evidence: tuple[EvidenceRecord, ...]


class EdgeObservation(HistoryRecord):
    revision: str
    source_id: str
    target_id: str
    relationship: str
    edges: tuple[DependencyEdge, ...]


class DependencyEvent(HistoryRecord):
    evidence_kind: Literal["history"] = "history"
    parent: str | None
    child: str
    kind: Literal["introduced", "modified", "removed"]
    before: EdgeObservation | None
    after: EdgeObservation | None


class HistoryGap(HistoryRecord):
    sha: str
    reason: str


class SymbolHistory(HistoryRecord):
    schema_version: Literal["1.0"] = "1.0"
    evidence_kind: Literal["history"] = "history"
    head_sha: str
    symbol: str
    coverage: Literal["partial", "complete"]
    occurrences: list[Occurrence] = Field(default_factory=list)
    events: list[DependencyEvent] = Field(default_factory=list)
    changed_commits: list[str] = Field(default_factory=list)
    change_frequency: int
    frequency_policy: str = "Distinct child commits changing observed definitions or outgoing links"
    diagnostics: list[HistoryGap] = Field(default_factory=list)


class _Snapshot(HistoryRecord):
    nodes: tuple[DependencyNode, ...]
    edges: tuple[DependencyEdge, ...]
    blobs: dict[str, str]
    gaps: tuple[str, ...]


_DDL = (
    """CREATE TABLE IF NOT EXISTS source_snapshots (
       generation TEXT, sha TEXT, payload TEXT NOT NULL, PRIMARY KEY(generation,sha))""",
    """CREATE TABLE IF NOT EXISTS source_comparisons (
       generation TEXT, child TEXT, parent TEXT, PRIMARY KEY(generation,child,parent))""",
    """CREATE TABLE IF NOT EXISTS dependency_events (
       generation TEXT, child TEXT, parent TEXT, source TEXT, target TEXT,
       relationship TEXT, payload TEXT NOT NULL,
       PRIMARY KEY(generation,child,parent,source,target,relationship))""",
    """CREATE TABLE IF NOT EXISTS component_changes (
       generation TEXT, child TEXT, parent TEXT, symbol TEXT, path TEXT,
       PRIMARY KEY(generation,child,parent,symbol,path))""",
    """CREATE TABLE IF NOT EXISTS symbol_occurrences (
       generation TEXT, sha TEXT, symbol TEXT, occurrence TEXT, path TEXT, payload TEXT NOT NULL,
       PRIMARY KEY(generation,sha,symbol,occurrence,path))""",
)


def _canonical(node: DependencyNode) -> str:
    return str(node.metadata.get("canonical_id", node.id))


def _snapshot(db: sqlite3.Connection, reader: GitReader, sha: str) -> _Snapshot:
    row = db.execute(
        "SELECT payload FROM source_snapshots WHERE generation=? AND sha=?", (_GENERATION, sha)
    ).fetchone()
    if row:
        return _Snapshot.model_validate_json(row[0])
    source = read_snapshot(reader, sha)
    if any(d.rule_id == "snapshot.unavailable" for d in source.diagnostics):
        db.execute("INSERT OR IGNORE INTO retry_source VALUES (?)", (sha,))
    # An enumerated tree containing no supported files is an empty source-edge set.
    # Read failures and all other coverage gaps still suppress lifecycle assertions.
    gaps = {
        f"{d.rule_id} ({d.file or 'revision'}): {d.reason}"
        for d in source.diagnostics if d.rule_id != "snapshot.empty"
    }
    gaps.update(
        f"{b.evidence[0].rule_id} ({b.evidence[0].file}): {b.reason}"
        for b in source.linked.boundaries
    )
    gaps.update(
        f"link.{d.reason} ({d.reference.evidence[0].file})"
        for d in source.linked.diagnostics
    )
    relevant_files = {n.source_file for n in source.linked.nodes}
    data = _Snapshot(
        nodes=source.linked.nodes,
        edges=source.linked.edges,
        blobs={p: oid for p, _, oid, _ in reader.tree_files(sha) if p in relevant_files},
        gaps=tuple(sorted(gaps)),
    )
    db.execute(
        "INSERT INTO source_snapshots VALUES (?,?,?)", (_GENERATION, sha, data.model_dump_json())
    )
    for node in data.nodes:
        observation = Occurrence(
            revision=sha,
            blob=data.blobs[node.source_file],
            canonical_id=_canonical(node),
            occurrence_id=node.id,
            file=node.source_file,
            evidence=tuple(node.evidence),
        )
        db.execute(
            "INSERT INTO symbol_occurrences VALUES (?,?,?,?,?,?)",
            (
                _GENERATION,
                sha,
                _canonical(node),
                node.id,
                node.source_file,
                observation.model_dump_json(),
            ),
        )
    return data


def _ambiguous_continuity(before: _Snapshot, after: _Snapshot) -> bool:
    def groups(data: _Snapshot) -> dict[str, set[str]]:
        paths: dict[str, set[str]] = defaultdict(set)
        for node in data.nodes:
            paths[_canonical(node)].add(node.source_file)
        return paths

    old, new = groups(before), groups(after)
    return any(
        max(len(old[k]), len(new[k])) > 1 and old[k] != new[k] for k in old.keys() & new.keys()
    )


def _edge_groups(data: _Snapshot) -> dict[tuple[str, str, str], list[DependencyEdge]]:
    groups: dict[tuple[str, str, str], list[DependencyEdge]] = defaultdict(list)
    for edge in data.edges:
        groups[(edge.source_id, edge.target_id, edge.relationship)].append(edge)
    return groups


def _meaning(edges: list[DependencyEdge]) -> set[tuple[object, ...]]:
    return {
        (
            edge.certainty, edge.confidence, e.rule_id, e.adapter,
            json.dumps(
                {key: edge.metadata[key] for key in (
                    "access", "operation", "fingerprint", "call_shape",
                ) if key in edge.metadata},
                sort_keys=True,
            ),
        )
        for edge in edges
        for e in edge.evidence
    }


def _observe(sha: str, edges: list[DependencyEdge]) -> EdgeObservation | None:
    if not edges:
        return None
    first = edges[0]
    return EdgeObservation(
        revision=sha,
        source_id=first.source_id,
        target_id=first.target_id,
        relationship=first.relationship,
        edges=tuple(edges),
    )


def _compare(
    db: sqlite3.Connection, parent: str | None, sha: str, before: _Snapshot, after: _Snapshot
) -> None:
    key = (_GENERATION, sha, parent or "")
    db.execute("INSERT INTO source_comparisons VALUES (?,?,?)", key)
    # An unavailable or unresolved input may explain a missing edge on either side.
    if before.gaps or after.gaps:
        return
    old_nodes = {n.id: n for n in before.nodes}
    new_nodes = {n.id: n for n in after.nodes}
    changed: set[tuple[str, str]] = set()
    for node_id in old_nodes.keys() | new_nodes.keys():
        old, new = old_nodes.get(node_id), new_nodes.get(node_id)
        if (
            old
            and new
            and (
                old.source_file == new.source_file
                and old.metadata == new.metadata
                and [e.snippet for e in old.evidence] == [e.snippet for e in new.evidence]
            )
        ):
            continue
        changed.update((_canonical(n), n.source_file) for n in (old, new) if n)
    old_edges, new_edges = _edge_groups(before), _edge_groups(after)
    for identity in sorted(old_edges.keys() | new_edges.keys()):
        left, right = old_edges.get(identity, []), new_edges.get(identity, [])
        if _meaning(left) == _meaning(right):
            continue
        event = DependencyEvent(
            parent=parent,
            child=sha,
            kind="introduced" if not left else "removed" if not right else "modified",
            before=_observe(parent or "", left),
            after=_observe(sha, right),
        )
        db.execute(
            "INSERT INTO dependency_events VALUES (?,?,?,?,?,?,?)",
            (*key, *identity, event.model_dump_json()),
        )
        changed.update(
            (_canonical(n), n.source_file)
            for nodes in (old_nodes, new_nodes)
            if (n := nodes.get(identity[0])) is not None
        )
    db.executemany(
        "INSERT INTO component_changes VALUES (?,?,?,?,?)",
        ((*key, symbol, path) for symbol, path in sorted(changed)),
    )


def indexed_history(
    reader: GitReader,
    db: sqlite3.Connection,
    ref: str,
    tip: str,
    complete: bool,
    symbol: str,
    path: str | None,
    since: float | None,
    until: float | None,
) -> SymbolHistory:
    checkpoint = db.execute("SELECT tip FROM checkpoints WHERE ref=?", (ref,)).fetchone()
    if checkpoint != (tip,):
        raise HistoryError("History checkpoint changed during the query")
    for statement in _DDL:
        db.execute(statement)
    db.execute("CREATE TEMP TABLE retry_source (sha TEXT PRIMARY KEY)")
    rows = db.execute(
        "SELECT c.payload FROM commits c JOIN reachability r ON c.sha=r.sha "
        "WHERE r.ref=? ORDER BY c.sha",
        (ref,),
    )
    shallow = reader.shallow_boundaries()
    gaps: list[HistoryGap] = []
    occurrences = []
    events = []
    changed = []
    for (record,) in rows:
        revision = Revision.model_validate_json(record)
        sha = revision.sha
        if (since is not None and revision.timestamp < since) or (
            until is not None and revision.timestamp >= until
        ):
            continue
        data = _snapshot(db, reader, sha)
        gaps.extend(HistoryGap(sha=sha, reason=reason) for reason in data.gaps)
        for parent in revision.parents or (None,):
            if sha in shallow and parent:
                gaps.append(HistoryGap(sha=sha, reason="Unavailable comparison parent"))
                continue
            before = (
                _snapshot(db, reader, parent)
                if parent
                else _Snapshot(nodes=(), edges=(), blobs={}, gaps=())
            )
            if parent:
                gaps.extend(HistoryGap(sha=parent, reason=r) for r in before.gaps)
            if _ambiguous_continuity(before, data):
                gaps.append(
                    HistoryGap(sha=sha, reason=f"Ambiguous source identity across {parent}")
                )
                continue
            key = (_GENERATION, sha, parent or "")
            if not db.execute(
                "SELECT 1 FROM source_comparisons WHERE generation=? AND child=? AND parent=?", key
            ).fetchone():
                _compare(db, parent, sha, before, data)
        for (payload,) in db.execute(
            "SELECT payload FROM symbol_occurrences WHERE generation=? AND sha=? AND symbol=? "
            "AND (? IS NULL OR path=?) ORDER BY path,occurrence",
            (_GENERATION, sha, symbol, path, path),
        ):
            occurrences.append(Occurrence.model_validate_json(payload))
        # Join each endpoint against occurrences on both sides, including removed symbols.
        for (payload,) in db.execute(
            """SELECT e.payload FROM dependency_events e WHERE e.generation=? AND e.child=?
               AND EXISTS (SELECT 1 FROM symbol_occurrences o WHERE o.generation=e.generation
               AND o.sha IN(e.child,e.parent) AND o.occurrence IN(e.source,e.target)
               AND o.symbol=? AND (? IS NULL OR o.path=?))
               ORDER BY e.parent,e.source,e.target,e.relationship""",
            (_GENERATION, sha, symbol, path, path),
        ):
            events.append(DependencyEvent.model_validate_json(payload))
        if db.execute(
            "SELECT 1 FROM component_changes WHERE generation=? AND child=? AND symbol=? "
            "AND (? IS NULL OR path=?) LIMIT 1",
            (_GENERATION, sha, symbol, path, path),
        ).fetchone():
            changed.append(sha)
    # Local Git objects can become available between runs. Retain this query's
    # partial observations in the response, then retry the snapshot next time.
    db.execute(
        "DELETE FROM source_comparisons WHERE generation=? AND "
        "(child IN (SELECT sha FROM retry_source) OR parent IN (SELECT sha FROM retry_source))",
        (_GENERATION,),
    )
    db.execute(
        "DELETE FROM symbol_occurrences WHERE generation=? "
        "AND sha IN (SELECT sha FROM retry_source)",
        (_GENERATION,),
    )
    db.execute(
        "DELETE FROM source_snapshots WHERE generation=? AND sha IN (SELECT sha FROM retry_source)",
        (_GENERATION,),
    )
    return SymbolHistory(
        head_sha=tip,
        symbol=symbol,
        coverage="complete" if complete and not gaps else "partial",
        occurrences=occurrences,
        events=events,
        changed_commits=changed,
        change_frequency=len(changed),
        diagnostics=sorted(set(gaps), key=lambda g: (g.sha, g.reason)),
    )


def _timestamp(value: datetime | None) -> float | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).timestamp()


def query_symbol(
    reader: GitReader,
    ref: str,
    symbol: str,
    *,
    index: Path | None,
    path: str | None,
    since: datetime | None,
    until: datetime | None,
    as_json: bool,
) -> str:
    def query(database: Path) -> SymbolHistory:
        return HistoryIndex(database, reader).symbol_history(
            ref,
            symbol,
            path=path,
            since=_timestamp(since),
            until=_timestamp(until),
        )

    if index is None:
        # gettempdir probes candidates for writability. Reject unsafe environment paths first.
        roots = (reader.root, reader.git_dir, reader.common_dir)
        for name in ("TMPDIR", "TEMP", "TMP"):
            if (candidate := os.getenv(name)) and any(
                Path(candidate).resolve().is_relative_to(root.resolve()) for root in roots
            ):
                raise HistoryError("Temporary history directory must be outside the checkout")
        temporary = Path(gettempdir()).resolve()
        if any(temporary.is_relative_to(root.resolve()) for root in roots):
            raise HistoryError("Temporary history directory must be outside the checkout")
        with TemporaryDirectory(dir=temporary) as directory:
            report = query(Path(directory) / "history.sqlite")
    else:
        report = query(index)
    if as_json:
        return report.model_dump_json(indent=2)
    lines = [f"{report.head_sha} ({report.coverage}) {symbol}: {report.change_frequency} changes"]
    for occurrence in report.occurrences:
        lines.append(f"{occurrence.revision} {occurrence.file}:{occurrence.evidence[0].line}")
    for event in report.events:
        edge = event.after or event.before
        if edge:
            lines.append(
                f"{event.child} [{event.parent or 'root'}] {event.kind} "
                f"{edge.source_id} -> {edge.target_id}"
            )
    lines.extend(f"{d.sha}: {d.reason}" for d in report.diagnostics)
    return "\n".join(lines)
