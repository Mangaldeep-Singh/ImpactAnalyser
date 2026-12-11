# Stage 8 — Git history and change intelligence

The local engine implements revision resolution, commit metadata, file diffs,
optional blame, source-backed symbol queries, dependency events, component
change frequency and a checkpointed SQLite index. The proposed tables and
contracts below preserve the original design context. The storage decision
is tracked in [ADR-006](adr/0006-git-history-index.md).

## Boundary and interfaces

Given a local repository and revision selectors, resolve immutable commit IDs once. Read trees and blobs at those IDs without switching branches. For each comparison parent, associate a commit with a file diff, each side of the diff with a blob and repository-relative path, and changed line spans with definitions extracted from that revision. A symbol occurrence joins to a canonical graph node by its adapter-owned, dialect-aware ID. The path locates evidence; moving a file alone cannot prove identity continuity.

Proposed package layout under `src/impactanalyser/`:

| Module | Contract |
|---|---|
| `history/git_reader.py` | Resolve refs and enumerate commits, parent-relative diffs, blobs and optional blame through a bounded local Git process. Return typed diagnostics for missing objects. |
| `history/models.py` | Immutable revision, file, occurrence and event records, plus a versioned history report. |
| `history/snapshot.py` and `history/source_query.py` | Analyze immutable blobs through isolated adapters and the linker. Compare parent-relative observations and preserve occurrence evidence. |
| `history/index.py` | Optional SQLite persistence and restartable indexing behind a repository-scoped interface. |
| `cli/main.py` | Proposed history command group over the same report service as future API consumers. |

Compare resolved **source** edge sets per snapshot. Identity includes source ID, relationship and target ID. Record an introduction or removal only with adequate coverage on both sides. A modification requires a matched edge and changed semantic attributes; a line-number shift alone updates evidence location. Unmatched targets, incomplete parsing and ambiguous renames retain explicit uncertainty. Co-change, frequency and blame are historical observations. They can annotate a source-backed edge but cannot create one or increase its certainty. See the [canonical contracts](architecture_decisions.md).

## Proposed Pydantic v2 contracts

- `Revision` carries repository ID, full Git object ID, ordered parent IDs and commit time. Treat object IDs as opaque across supported Git hash formats.
- `FileDelta` records parent and child revisions, change kind, nullable old/new path and blob IDs, and old/new line ranges. An addition has no old side; deletion has no new side.
- `SymbolOccurrence` identifies revision, blob, path, lines and canonical node ID when resolved. `DependencyEvent` contains parent-relative event kind, edge identity, certainty and before/after source evidence (revision, file, line, snippet or reference, rule ID).
- `BlameSpan` associates a revision/path/line interval with an attributed commit and origin path/line where available. Boundary and unavailable states are explicit. Attribution does not identify responsibility for defects.
- The MVP-approved [history compare report v1](day-30-mvp.md#one-report-across-cli-storage-and-http) defines the comparison response, evidence revision labels and worked JSON body for CLI, persistence and HTTP. Order results deterministically by parent ordinal where applicable, then path, line and rule. Commit analysis and history queries are separate future operations.

## SQLite proposal

Use one private index per repository outside the checkout. Table keys below are within that index. Enforce foreign keys to indexed records; retain unavailable Git object IDs as provenance with coverage flags rather than fabricating parent rows.

| Table or view | Key and contents |
|---|---|
| commits | Commit SHA primary key, tree SHA, committed time, coverage state. |
| parents | Primary key (child SHA, parent ordinal), parent SHA, availability. Ordinals preserve Git merge-parent order. |
| file_diffs | Diff ID, child SHA, comparison parent (empty-tree sentinel for root), ordinal, status, both paths/blobs and line ranges. Unique (child, comparison parent, ordinal). |
| symbol_occurrences | Occurrence ID, revision, blob, path, span, nullable canonical node ID and extraction rule/version. Index (revision, node ID). |
| dependency_events | Event ID, diff ID, kind (introduced, modified, removed), source/target IDs, relationship, certainty and before/after evidence references. Store revision-scoped evidence with each event or in a referenced evidence table. |
| blame_spans | Key (revision, path, start line, policy version), end line, attributed SHA, origin coordinates, boundary reason. Populate only when requested. |
| change_frequency | Derived query over reachable commits in an explicit time window. Count distinct child commits per path or resolved node; disclose rename policy and deduplicate merge-parent comparisons. |
| incident_links | Optional external incident ID, verified source reference, linked SHA and mapping basis. Enable only with authorized, reliable incident data and traceable mappings. Missing data yields unavailable correlation. |
| checkpoints | Key (ref, analysis fingerprint), indexed tip, history boundary/completeness, schema version. Fingerprint adapter versions, exclusions and merge policy. |
| reports | For the demo, use the [report retrieval contract](day-30-mvp.md#sqlite-report-retrieval-contract). Any future index-specific lookup metadata stays outside the comparison response. |

Index updates and invalidation are specified in [ADR-006](adr/0006-git-history-index.md).

## Retention and rebuild

Comparison reports expire after 30 days. Run
`impactanalyser history prune --repo <repo> --index <external.sqlite>`
to delete expired reports and associated options, origin and enrichment
rows. Gate audit events have separate retention and this command preserves
them. Git-derived history stays queryable for the selected reachable ref
and time window. Build a fresh index at a separate path to retire an old
derived generation or reclaim space. Verify the same ref and symbol
queries against both indexes before changing the configured path. Preserve
the original archive if it contains reports or sign-offs.

## Proposed CLI

| Invocation | Comparison and result |
|---|---|
| `impactanalyser history compare FEATURE --base main --repo . --format json` | Resolve local tips, compare their unique merge base with FEATURE, record both requested base tip and effective base. Default base is main; an explicit base overrides it. Report missing or multiple merge bases as unavailable comparison. |
| `impactanalyser history commit SHA --repo . --format text` | Compare to first parent by default; an explicit `--parents all` emits separate labeled comparisons. Use empty tree only for a proven root. |
| `impactanalyser history query --ref main --path app/orders.py --repo . --format json` | Query reachable changes by path. Use `--symbol` for a canonical ID, optional `--index` to reuse snapshots, and `--since` and `--until` to bound the time window. |

All three accept text and versioned JSON. Exit 0 for a usable complete or explicitly partial report, 1 for operational failure or an unavailable required comparison, 2 for invalid invocation. Partial outputs carry machine-readable reasons. An unavailable comparison must never look like a successful empty diff.

## Local safety and edge behavior

Use fixed argument vectors, validated commit selectors, option termination, literal pathspecs and NUL-delimited path output. Disable hooks, external diff/textconv helpers, replacements, lazy fetching and optional locks. Never invoke project scripts, checkout, fetch, initialize submodules or execute configured filters. Read raw blobs with size limits; bound subprocess time, output and diagnostics. Keep the index and reports outside the scanned tree. Minimize stored snippets, author data and sensitive paths.

Detached HEAD uses its SHA and a null branch. For a shallow boundary or missing parent, report the unavailable range and omit unsupported event claims. A real root has an independently readable commit with no parents. Analyze deleted symbols from the parent blob. Preserve both paths on a rename with Git's similarity evidence, and disclose when rename detection is inconclusive. For merges, keep each parent comparison separate; never infer an introduction solely because one parent lacked the edge.
