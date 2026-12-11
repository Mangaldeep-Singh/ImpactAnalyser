# Architecture

ImpactAnalyser uses an offline Python analysis pipeline. Inventory and Git
history run through their own CLI commands. History comparison reads raw
Git blobs, dispatches isolated source adapters, links observations, and
compares incoming dependency paths. Runtime synthesis, planning and static
verification are available through the CLI. The local API and dashboard
use the same comparison and report services. The
[release procedure](maintenance.md) documents clean-install verification
and the hosted CI gates.

```mermaid
flowchart LR
    Checkout --> Inventory --> CLI
    Inventory --> Adapters --> IR --> Linker --> Graph --> Impact
    GitHistory --> Impact
    Impact --> Verification
    Impact --> Orchestrator --> Planner --> Verification
    Verification --> Reports
    Reports --> API
    Reports --> Dashboard
    Reports --> HistoryStore
```

| Component | Responsibility and interface | Inspection evidence and maturity |
|---|---|---|
| Repository inventory | Local path and exclusions → sorted, versioned InventoryReport with failures and skips | Committed inventory CLI; stationary checkout assumption |
| Git intelligence | Revision pair → parent-relative file changes and provenance | Local reader, CLI and SQLite file-history index run. Symbol queries return revision-scoped source occurrences and parent-relative dependency events. |
| Python adapter | Source → definitions, imports, ORM observations, literal SQL and HTTP references | Shared qualified-ID extractor and isolated `analyze_python`. |
| PostgreSQL | SQL → DDL declarations and DML references | `analyze_postgres` parses supported SQL and retains qualification hints. |
| Oracle | PL/SQL declarations and anchors → nodes and unresolved references | `analyze_oracle` extracts a conservative lexical and DDL subset and reports coverage boundaries. |
| OpenAPI | JSON/YAML → operation nodes, schemas and properties | `analyze_openapi` emits source observations. Comparison detects structural changes to existing operations and removed operations. |
| Migration adapter | Alembic AST and Flyway/Liquibase SQL or YAML → operation observations | Local target and action extraction records lexical upgrade/downgrade phase for Alembic. |
| Canonical IR | Adapters → Pydantic nodes, edges, references and boundaries | `AdapterResult` v1 validates evidence, local endpoints, duplicate IDs and certainty bounds. |
| Symbol resolution | Combined nodes and references → edges and unresolved references | Combined adapter snapshots use dialect identities, source occurrences and application scope, retaining ambiguous candidates as diagnostics. |
| Dependency graph | Nodes and edges → reachable nodes | NetworkX MultiDiGraph traverses incoming consumer-to-target edges and selects deterministic paths using weakest-hop certainty. |
| Impact and risk | Change set plus graph → affected consumers with evidence paths and risk findings | Revision comparison checks supported PostgreSQL, Oracle and OpenAPI declarations and forward migration intent and surviving head references. A rename can surface the removed identity. Dynamic SQL and unresolved names produce partial coverage. |
| Agent orchestrator | Structured findings → bounded interpretations | Three runtime specialists use bounded structured findings and report-local citations. The risk specialist also cites bounded unknown diagnostics. The offline backend is deterministic. Trusted providers can implement the same interface. Invalid or late responses fall back to the offline result. |
| Migration planner and verification | Findings → staged recommendations → claims checked against evidence and test results | The planner generates phased rollout and rollback gates. Verification checks report identity, plan structure and supplied source evidence. Operational checks require manual evidence. A nullable addition can qualify for an additive plan while unresolved evidence retains its manual gates. |
| CLI | Local inputs → text or JSON | Inventory and local history comparison commands run. History comparison returns source impact and can persist its report with an explicit index path outside the checkout. |
| FastAPI and Streamlit | Validated requests → common reports → dashboard views | Loopback FastAPI and Streamlit share typed reports, witnessed paths and scoped manual gates. |
| SQLite metadata and analysis history | Private store outside scanned checkout | [ADR-006](adr/0006-git-history-index.md) is accepted. Cold/warm query equivalence, expiry pruning, rebuild and future-schema refusal are verified locally. |

[Accepted decisions](architecture_decisions.md) specify dialect-aware canonical IDs, isolated adapters, a separate linker and structured evidence (file, line, snippet, rule ID where applicable). Keep ambiguous references unresolved. An inferred or unknown hop limits the certainty of its entire path; confidence is a separate bounded measure. [Feasibility](feasibility-study.md) records parser boundaries. The read-only boundary excludes production connections, migration execution and writes into scanned repositories.

The [Day-30 MVP design trace and interface contracts](day-30-mvp.md) follow one removed PostgreSQL column to a surviving Python query, specify the direction of impact traversal, and carry one example report unchanged through SQLite and HTTP retrieval. The owner accepted these design gates for the MVP on 2026-12-01; the four CLI scenarios have runtime fixture coverage. The legacy HTTP lookup returns the exact stored JSON. Versioned HTTP detail adds graph and gate views along with optional persisted synthesis, planning and verification.

## Local API and dashboard

Both launchers bind to loopback. Set the allowed repository root and an external
report store in each PowerShell session before starting a surface.

```powershell
$env:IMPACTANALYSER_REPOSITORY_ROOT = 'D:\Build_with_codex'
$env:IMPACTANALYSER_STORE_DIR = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\reports'
& .\.venv\Scripts\impactanalyser.exe serve --port 8000
# In another session with the same environment settings
& .\.venv\Scripts\impactanalyser.exe ui --port 8501
```

Install the `dashboard` extra for Streamlit. Set `IMPACTANALYSER_REPORT_DB`
to load an existing CLI SQLite report file. `POST /v1/compare` writes to the
configured store. `GET /v1/reports` lists active reports, and the versioned
report routes expose stored details, blast radius and manual gates. The
approved `GET /reports/{report_id}` returns the original report payload.
`POST /v1/callers`, the dashboard caller workflow, and the `callers` CLI
share a read-only source query at one committed ref. See the
[caller lookup controls](user-guide/dashboard-labels.md#caller-lookup).

## Adapter coverage

For revision comparisons, migration dialect selection uses an explicit `postgres/` or
`oracle/` path segment or a supported Liquibase changeset selector. Ambiguous selections
remain diagnostics. Forward DDL observations describe inferred migration intent. Snapshot
comparison and the verifier operate on local source artifacts. The additive fast path
requires positive proof of appended unconstrained nullable columns across the compared changes.

| Adapter | Fixture-backed extraction | Limits |
|---|---|---|
| Python | Scoped definitions/imports, callable signatures and static calls, SQLAlchemy mappings and visible writes, literal SQL, HTTP calls and routes | Dynamic dispatch, unpacked call compatibility, computed SQL, and ORM lifecycle effects stay uncertain. |
| OpenAPI | OpenAPI 3.0/3.1 operation IDs, schemas, properties and schema reference pointers | Structural checks are partial. External and non-schema references and webhooks receive coverage diagnostics. |
| PostgreSQL | CREATE TABLE, ALTER TABLE column declarations, CREATE VIEW, SELECT, INSERT, UPDATE, DELETE, MERGE, CTEs and joins | Search paths and derived-column lineage can require manual resolution. |
| Oracle | Qualified declarations, quoted columns, package members, static calls and DML, synonyms, triggers, anchored declarations and database links | Lexical PL/SQL coverage is partial. Overloads, dynamic targets and remote resolution require manual review. |
| Migrations | Literal Alembic operations, SQL DDL changes, Liquibase YAML changes | Dynamic calls, external includes and unsupported operations or formats have explicit boundaries. |

Adapter evidence includes file, line, snippet, rule ID, adapter and certainty. Database column IDs retain the established typed `/column/` segment. For example, quoted `"ExternalRefId"` on unquoted `HR.CUSTOMER` is `oracle://HR/CUSTOMER/column/ExternalRefId`.

## Language profiles and ML lifecycle

The language registry owns artifact detection, labels, layers and support
status. Profiling reads the committed Git tree and bounded source blobs
without running adapters. Snapshot analysis uses the same classification.
An explicit language selection records excluded supported files as
`snapshot.language_scope` diagnostics and marks comparison coverage partial.

ML adapters contribute `ml://` nodes and local observations to the shared
linker. Notebook cells use one-based `notebook.ipynb#cell-N:line` evidence.
IPython commands receive explicit diagnostics. Static SQL loads reuse the
existing SQL linker. DataFrame columns, Feast features, dbt dependencies and
ML config links retain ambiguity or unknown boundaries where provenance is
insufficient. The analysis does not load model binaries or run a notebook,
migration or pipeline.

Training–serving skew uses paired source contracts and evidence from both
sides. Skew findings are capped at inferred. Affected ML consumers receive
rollout guidance for feature backfill, model re-evaluation and the serving
contract. Operational verification requires manual evidence.

## Local preview and release governance

Committed comparisons retain the v1 report envelope. Working-tree previews
share the source adapters and linker, read bounded tracked and non-ignored
inputs directly, and keep a capture digest with no head commit SHA.
The capture never invokes checkout filters. Evidence retrieval uses the
report's exact Git blobs or checks the preview fingerprint before showing
working-tree lines.

The SQLite report archive has additive tables for local checkout provenance
and the append-only gate audit. A resolver revalidates the repository and
effective commit pair before applying approvals. Verification keeps baseline
diagnostics visible, treats undecided in-scope gates as manual, and refuses
release readiness when a confirmed impact or global analysis gap remains.

The export package renders offline HTML, Markdown, and bounded source diffs
from stored reports. CI evaluates an explicit merge policy against the same
deterministic report and emits SARIF 2.1.0 annotations. See the
[workflow guide](user-guide/workflow-governance.md) for commands and limits.

## Callable and data-write impact

TypeScript, JavaScript, and Java use precompiled tree-sitter grammars.
The adapters emit declarations, static calls, and cross-layer references
with source spans. The linker resolves shared operation IDs across Spring
handlers, OpenAPI descriptions, and TypeScript clients. Java overloads
retain distinct signature identities. Static incompatibilities can be
confirmed. Calls with unresolved dispatch or argument shape require review.

The SQL registry routes MySQL and T-SQL to dialect-aware SQLGlot analysis.
Schema identity preserves source spelling for these dialects because
deployment case and collation settings vary. Replay applies supported
Flyway and Liquibase changes and feeds the existing read/write graph.
Dynamic SQL and remote database identities remain unknown.
Java dispatch that needs a classpath, Java JPQL without a native query,
and Prisma model calls without a static mapping require manual review.
Foreign repository code and database scripts remain read-only inputs.

The isolated adapters emit call and access observations. The linker resolves
them to consumer-to-dependency edges while preserving dialect and application
scope. Reverse traversal starts at the dependency. A comparison requires
surviving head evidence for callers and readers. A structural Python or Oracle
body change triggers inferred review and ignores formatting-only edits.
Python argument shapes can confirm an incompatible signature only when the
static head call violates the new signature and bound against the old one.

Static DML observations distinguish read and mutation targets. When a writer
appears or changes, the comparer follows surviving reads and callers from the
written table or column. Its findings cite the head writer separately from the
base and head reader path. Write-to-read and body reviews are capped at
inferred, with unknown links retaining unknown certainty. Behavior-only
reports select manual review in the planner. Verification remains structural.
The v1 comparison format accepts legacy records and adds typed
[finding kinds and writer evidence](user-guide/outputs.md#finding-kinds).
