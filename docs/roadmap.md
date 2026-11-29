# SDLC roadmap

Status describes the inspected checkout, including uncommitted work. NOT_STARTED means no implementation evidence for the stage deliverable. IN_PROGRESS includes partial contracts or prototypes. BLOCKED requires a named impediment. COMPLETED requires the acceptance checks and recorded evidence. Governance inspection does not authorize Stage 1 implementation.

Priority P0 gates the core analysis or release, P1 extends the product, P2 governs longer-term operation. Dependencies below are acceptance gates. Early scaffolding can exist before a gate closes.

| Stage and objective | Scope and concrete tasks | Depends on | Priority | Deliverable | Acceptance and required tests | Status and evidence |
|---|---|---|---|---|---|---|
| 1. Repository initialization and audit | Inventory tracked files, verify baseline and remote ownership, reconcile branch policy | — | P0 | Baseline audit | Inspect history, ignore probes, approved remote and stable branch | IN_PROGRESS — baseline exists; remote absent |
| 2. Product requirements analysis | Map personas to change scenarios; define evidence, exclusions and acceptance examples | 1 | P0 | Requirements matrix | Walk representative and unsupported scenarios against signed-off criteria | IN_PROGRESS — inventory brief only |
| 3. Technical feasibility assessment | Probe dialect limits, history availability and scale on synthetic inputs | 2 | P0 | Feasibility findings | Reproduce representative probes and record unresolved risks | IN_PROGRESS — qualitative study |
| 4. High-level system architecture | Define trust boundaries, data flow and component contracts; review ADRs | 3 | P0 | Reviewed design | Trace an example across interfaces and identify unknowns | IN_PROGRESS — five decisions recorded |
| 5. Database and data model design | Define analysis identity, SQLite retention, schema evolution and offline storage | 4 | P0 | Logical model and storage decision | Review round-trip, expiry and upgrade fixtures | IN_PROGRESS — shared models exist; storage design open |
| 6. API, CLI and module interface design | Version reports; specify command errors and API request/response boundaries | 5 | P0 | Interface specifications | Validate schema and error examples for each public interface | IN_PROGRESS — CLI and inventory contract |
| 7. Repository inventory engine | Walk checkout, route artifacts, normalize paths and report failures | 6 | P0 | Validated inventory CLI | Meet inventory brief including repeated scans, link handling and clean install | IN_PROGRESS — working-tree engine and tests |
| 8. Git intelligence engine | Read local revisions, handle renames and shallow history; attach provenance | 7 | P0 | Revision change set | Synthetic branches, merge and missing-base fixtures produce explicit outcomes | NOT_STARTED |
| 9. Canonical intermediate representation | Normalize qualified identities, evidence and certainty; reconcile scanner IDs | 6, 7 | P0 | Versioned IR contracts | Round-trip data; distinguish quoted names and validate evidence bounds | IN_PROGRESS — models and ID helpers |
| 10. Language and database adapters | Map Python, API and dialect artifacts to definitions and unresolved references | 7, 9 | P0 | Isolated adapters and coverage matrix | Positive, malformed and unsupported fixtures per claimed rule | IN_PROGRESS — AST and SQL helper |
| 11. Symbol resolution and cross-adapter linking | Resolve by namespace and type; retain ambiguous candidates | 9, 10 | P0 | Deterministic link results | Case collisions, missing evidence and permutations preserve correct outcomes | IN_PROGRESS — standalone resolver |
| 12. Dependency graph and impact engine | Define edge direction, traverse dependents and explain risks | 8, 11 | P0 | Evidence-backed impact report | Cycle, parallel-edge and weakest-hop cases return expected consumers | IN_PROGRESS — graph primitives |
| 13. AI agent orchestration | Bound inputs to structured reports; validate output and handle failure | 12 | P1 | Optional orchestration contract | Stub model outputs including malformed and unsupported claims | NOT_STARTED |
| 14. Migration planning and verification | Generate staged recommendations and independently check supporting facts | 13 | P1 | Plan and verification report | Synthetic breaking and safe changes expose unverified steps | NOT_STARTED |
| 15. CLI, API and dashboard | Present common results, validate user inputs and align error semantics | 12, 14 | P1 | Three presentation surfaces | Run equivalent success and error scenarios across surfaces | IN_PROGRESS — CLI only |
| 16. Automated testing | Integrate contract, regression and end-to-end suites across supported platforms | 15 | P0 | Repeatable quality suite | Execute matrix, record skips and resolve acceptance-critical gaps | IN_PROGRESS — pytest suite |
| 17. Security and performance engineering | Measure parser and graph costs; verify untrusted-checkout boundaries | 16 | P0 | Threat review and measured budgets | Run benign boundary fixtures and repeatable workload benchmarks | IN_PROGRESS — threat model and bounded reads |
| 18. Independent code and architecture review | Review contracts, findings and threat controls; disposition issues | 17 | P0 | Independent review record | Recheck fixes and document residual risks | NOT_STARTED |
| 19. Packaging, CI/CD and deployment | Build wheel, smoke-test isolated install and configure release gates | 18 | P0 | Verified distribution and release workflow | Run CI and installed CLI outside checkout; deployment needs approval | IN_PROGRESS — Hatchling configuration |
| 20. Maintenance and continuous improvement | Triage regressions, track compatibility and revisit coverage and ADRs | 19 | P2 | Maintenance cadence and issue record | Reproduce reported regressions and verify release-to-release compatibility | NOT_STARTED |

## Milestones and critical dependencies

Foundation (1–6) feeds inventory (7). Revision provenance (8) and semantic analysis (9–11) join at impact reporting (12). For the full product, the longest precedence chain by stage count is 1 → 2 → 3 → 4 → 5 → 6 → 7 → 9 → 10 → 11 → 12 → 13 → 14 → 15 → 16 → 17 → 18 → 19 → 20. Stage 8 can proceed alongside 9–11 after inventory acceptance. This is a dependency-based critical path; elapsed-time criticality requires estimates. Apply testing and security throughout; stages 16–18 are integrated acceptance gates.
