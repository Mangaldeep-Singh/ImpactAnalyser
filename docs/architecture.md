# Architecture

The target is an offline Python analysis pipeline. The inventory CLI currently exercises the first route below. The remaining arrows describe intended integration; several nodes already have isolated implementations.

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
| Git intelligence | Revision pair → parent-relative file changes and revision-scoped symbol evidence | [Stage 8 design](git-history-engine.md) proposed; runtime pending. Historical associations remain separate from source edges. |
| Python adapter | Source → definitions with line locations | Both inventory and single-file scanning use the same qualified-ID extractor (23b7efe) |
| SQL and PostgreSQL | Dialect and text → parsed statements, eventually declarations and references | SQLGlot helper returns rendered SQL; PostgreSQL adapter and dependency extraction planned |
| Oracle | PL/SQL declarations and anchors → nodes and unresolved references | Current module returns static coverage text. Extraction and per-source coverage findings planned |
| OpenAPI | JSON/YAML → operation nodes and contract changes | Inventory checks version markers; semantic comparison planned |
| Canonical IR | Adapters → Pydantic nodes, edges, references, evidence and findings | Core models and ID helpers exist. Inventory report has its own version |
| Symbol resolution | Combined nodes and references → edges and unresolved references | Standalone resolver filters by name, expected type and namespace prefix. Global case folding requires reconciliation with dialect-aware identity |
| Dependency graph | Nodes and edges → reachable nodes | NetworkX MultiDiGraph and sorted descendants exist. Verify impact direction when integrating reference edges |
| Impact and risk | Change set plus graph → affected consumers with evidence paths and risk findings | Certainty helpers exist; integrated risk rules and change-to-impact pipeline planned |
| Agent orchestrator | Structured findings → bounded interpretations | Planned; model suggestions cannot create confirmed graph edges |
| Migration planner and verification | Findings → staged recommendations → claims checked against evidence and test results | Planned runtime components. Repository skills provide development guidance only |
| CLI | Local inputs → text or JSON | Typer commands include repository inventory; comparison CLI planned |
| FastAPI and Streamlit | Validated requests → common reports → dashboard views | Framework dependencies declared; service and dashboard planned |
| SQLite metadata and analysis history | Private store outside scanned checkout | Day-30 report retrieval contract approved for the MVP; optional Git history index remains proposed |

[Accepted decisions](architecture_decisions.md) specify dialect-aware canonical IDs, isolated adapters, a separate linker and structured evidence (file, line, snippet, rule ID where applicable). Keep ambiguous references unresolved. An inferred or unknown hop limits the certainty of its entire path; confidence is a separate bounded measure. [Feasibility](feasibility-study.md) records parser boundaries. The read-only boundary excludes production connections, migration execution and writes into scanned repositories.

The [Day-30 MVP design trace and interface contracts](day-30-mvp.md) follow one removed PostgreSQL column to a surviving Python query, specify the direction of impact traversal, and carry one example report unchanged through SQLite and HTTP retrieval. The owner accepted these design gates for the MVP on 2026-12-01; runtime integration is pending.
