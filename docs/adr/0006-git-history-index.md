# ADR-006 — Local SQLite index for Git history

Date: 2026-11-30

Status: Proposed

The local implementation indexes commits and parent-relative file diffs with ref checkpoints and stores expiring comparison reports. The implementation also caches linked snapshots by source generation and commit, and compares each child with its available parents for symbol queries. Each event retains the source evidence on its respective revision. Incomplete comparisons suppress lifecycle claims. The decision remains Proposed pending release-level retention and representative-scale performance verification.

## Context and problem

Repeated history queries can revisit the same immutable commits and blobs. A ref name can move, a shallow repository can gain parents, and adapter upgrades can change extracted evidence. How should subsequent runs reuse work without presenting stale findings?

## Decision proposed

Keep Git as the source of truth and make the local SQLite index disposable. Store the [history records](../git-history-engine.md) outside the scanned checkout. Resolve the requested tip at run start. For a compatible checkpoint whose tip is an ancestor, walk newly reachable commits, including side branches merged since the checkpoint. Use unique keys and transactions so retries are idempotent. Publish the new checkpoint only after all promised rows and coverage diagnostics are committed; readers see the previous complete generation during a failed update.

If ancestry diverges, rebuild ref reachability from the new tip. Keep unrelated immutable rows out of ref-scoped results. Recheck missing parents even for an unchanged tip after a shallow clone deepens. On schema or fingerprint incompatibility, rebuild derived rows in a new generation before switching readers. An unavailable object produces partial coverage, never a complete checkpoint for that range.

## Alternatives considered

On-demand reads minimize local storage and remain the fallback for one-off analysis. Flat JSON snapshots are portable but expensive to update and deduplicate. A shared database introduces deployment and credential requirements before cross-user queries are justified.

## Consequences and risks

Local indexes can improve repeated queries but consume disk and retain sensitive history. Require explicit retention and purge behavior before release. Bound concurrent writers and test interruption, retry, ref movement and deepening against a fresh rebuild. Benchmark cold and warm queries before accepting indexing as the default.

## References

[Stage 8 design](../git-history-engine.md) and [test strategy](../testing.md).
