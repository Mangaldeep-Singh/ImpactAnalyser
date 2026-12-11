# ADR-006 — Local SQLite index for Git history

Date: 2026-11-30

Status: Accepted (2026-12-11)

The local implementation indexes commits and parent-relative file diffs,
caches linked snapshots by source generation, and compares each child with
available parents for symbol queries. Each event retains revision-scoped
evidence. Incomplete comparisons suppress lifecycle claims. Verification
covers pruning, cold-equivalent rebuild, future schema refusal and measured
query performance. See [release evidence](../security-and-performance.md).

## Context and problem

Repeated history queries can revisit the same immutable commits and blobs. A ref name can move, a shallow repository can gain parents, and adapter upgrades can change extracted evidence. How should subsequent runs reuse work without presenting stale findings?

## Decision

Keep Git as the source of truth and make the local SQLite index disposable. Store the [history records](../git-history-engine.md) outside the scanned checkout. Resolve the requested tip at run start. For a compatible checkpoint whose tip is an ancestor, walk newly reachable commits, including side branches merged since the checkpoint. Use unique keys and transactions so retries are idempotent. Publish the new checkpoint only after all promised rows and coverage diagnostics are committed; readers see the previous complete generation during a failed update.

If ancestry diverges, rebuild ref reachability from the new tip. Keep unrelated immutable rows out of ref-scoped results. Recheck missing parents even for an unchanged tip after a shallow clone deepens. On schema or fingerprint incompatibility, rebuild derived rows in a new generation before switching readers. An unavailable object produces partial coverage, never a complete checkpoint for that range.

## Alternatives considered

On-demand reads minimize local storage and remain the fallback for one-off analysis. Flat JSON snapshots are portable but expensive to update and deduplicate. A shared database introduces deployment and credential requirements before cross-user queries are justified.

## Consequences and risks

Reports expire 30 days from creation and can be pruned explicitly with
`history prune`. Pruning removes associated origin, options and details.
Gate audits retain a separate lifecycle. Derived Git rows can be rebuilt at
a new external path. SQLite writes are serialized and unsupported future
schemas are refused. The representative benchmark verified identical cold
and indexed outputs. Association with an external incident system remains
optional and depends on verified incident evidence.

## References

[Stage 8 design](../git-history-engine.md) and [test strategy](../testing.md).
