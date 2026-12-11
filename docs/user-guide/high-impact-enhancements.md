# High-impact enhancement assessment

[Guide index](README.md)

Feature Wave C implemented the core of proposals 1–5. The
[workflow guide](workflow-governance.md) describes available commands,
release controls and export limits. The rankings below preserve the
original assessment.

These are proposals ranked by leverage against the implemented CLI,
FastAPI, Streamlit, SQLite and deterministic analysis pipeline. The live
ClearLedger runs make the strongest product gaps visible. The removal
comparison found 17 impacts, the account scenario preserved ambiguity,
and the Oracle scenario left runtime dependencies open. Even `main`
against itself retains 390 baseline diagnostic rows. The ranking favors
features that let an engineer prove, review, share or act on these results
without weakening the evidence contract.

| Priority | Proposal | Problem and product value | Architecture fit and complexity |
|---:|---|---|---|
| 1 | **Auditable manual-gate sign-off** | The UI surfaces manual gates and structural checks. Teams still need to assign owners, attach proof, and record decisions for the exact change. A shared sign-off record turns a review checklist into a reusable release artifact. | Store append-only decisions tied to report ID, evidence pointer and compared commits beside the immutable report. Show open, accepted and superseded decisions in **Manual-review gates**, and validate freshness separately from structural preflight. **High**. |
| 2 | **CI pull-request gate and SARIF export** | A finding seen only after a local run can miss the code-review window. A reproducible check can surface confirmed regressions and route unresolved high-risk changes to human review. | Wrap `history compare` in a CI job. Add an explicit policy and deterministic SARIF mapping from source spans and findings. Use the no-change control and all four ClearLedger scenarios to verify thresholds and stable identities. **Medium**. |
| 3 | **One-click revision diff and source evidence viewer** | Engineers currently read excerpts and hop lists, then switch to an editor to inspect surrounding code. Side-by-side committed spans reduce triage time and clarify changed versus surviving context. | Add a bounded blob/span view over the local Git reader, anchored to report SHAs. Expose it in the inspector with safe path resolution. Include the migration or DDL change, the consumer context and direct links to the relevant hop. **Medium**. |
| 4 | **Evidence-linked Markdown and HTML report export** | The existing JSON is portable but requires a reader. Reviewers and release owners need a compact artifact with the blast radius, decisions and citations. | Render local Markdown and standalone HTML from the versioned report bundle. Include a PR comment preview, collapsible baseline diagnostics, and an option to omit snippets for wider sharing. **Medium**. |
| 5 | **Uncommitted working-tree preview** | The user can inventory a checkout today, but impact comparison starts from committed Git objects. A preview catches regressions while edits are still in progress. | Add a distinct snapshot adapter for a bounded worktree or index, with explicit provenance and stable content digests. Preserve committed-report semantics and handle concurrent file edits and junctions. **High**. |
| 6 | **Graph search, focus and retained navigation** | One target at a time keeps graphs readable, but large target and consumer lists can be difficult to explore. Search and focus can put the actionable path first. | Extend the Streamlit view model with canonical-ID and path search, selected-node focus, waypoint navigation and synchronized highlighting in the evidence table. Keep the stored witness graph authoritative. **Medium**. |
| 7 | **Deduplicated baseline grouping** | The no-change control still reports 390 baseline diagnostic rows. Grouping identical issues across revisions would help reviewers see what actually changed. | Add a view-level group key based on scope, rule, file, and equivalent source evidence. Show base/head occurrences and distinct counts, with links back to every raw diagnostic. **Medium**. |
| 8 | **Cross-repository workspace linking** | ClearLedger shows the value of linking apps in one checkout. Real estates also split APIs, consumers and schema projects across independent repositories. | Add explicit workspace manifests with pinned refs, ownership, and namespace context. Build a workspace link index over the current adapter IR and retain repository plus revision in every witness. **High**. |
| 9 | **Read-only PostgreSQL and Oracle catalog enrichment** | Dynamic SQL, aliases, remote objects and environment-specific schemas leave source-only limitations. A sanitized catalog snapshot can document the schema that actually exists in a controlled environment. | Define a separate metadata adapter with environment and snapshot provenance. Start with supplied catalog dumps or isolated test databases and controlled credentials. Preserve repository safety boundaries and surface catalog/source disagreements. **High**. |
| 10 | **Provider comparison and grounding demonstration** | The offline default is reproducible. Teams investigating alternate providers need to see exactly which outputs the validator accepts, downgrades or rejects. | Use the existing provider protocol with explicit opt-in and privacy controls. Add a local adversarial stub demo for bogus citations, certainty escalation, malformed output and timeout, with side-by-side results and fallback metrics. Add real providers only after an approved transmission and data-handling design. **Medium**. |
| 11 | **Broader language and warehouse adapters** | The current source families leave gaps in services and analytics stacks beyond Python, OpenAPI, PostgreSQL and Oracle. Additional adapters increase useful graph coverage across the estate. | Prioritize one language or warehouse based on observed fixture gaps. Use the current adapter contracts, canonical IDs, explicit unknowns, migration semantics and isolated link pass. Repeat the positive, negative and ambiguity matrix for each adapter. **High**. |

Complexity reflects implementation and verification effort. **Low** would
mean an isolated change, **Medium** means a bounded multi-module feature,
and **High** means new data provenance, persistence or analysis contracts.
The order weighs product value and risk reduction together.
