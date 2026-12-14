# Development log

## 2026-11-29 — Governance preparation / GOV-001

Established the stage gates, architectural capability inventory, feasibility assessment, testing strategy, decision register, templates and unreleased changelog. Consolidated project instructions and linked the documentation from the README.

Files: AGENTS.md, README.md, CHANGELOG.md, docs/{roadmap,architecture,feasibility-study,testing,development-log}.md, docs/adr/ and docs/templates/.

Verification scope: documentation links, roadmap dependencies, status vocabulary, Markdown structure and staged diff. Application tests and type checks are outside this documentation check. The inventory and skill-library changes were already present in the inspected checkout. No remote or CI workflow was configured.

Commit evidence: baseline d30289d and Git workflow 5122dc5. Locate this entry's introducing commit with `git log --diff-filter=A --format=%H -- docs/development-log.md`. Next step: obtain approval for the Stage 1 audit and confirm the intended GitHub repository.

Documentation check results: 16 Markdown files checked for balanced fences, 17 local links resolved, and all 20 roadmap rows passed ordering, predecessor and status checks. Mermaid rendering was not tested.

## 2026-11-30 — Stage 1 and inventory baseline audit

Configured the requested origin locally. GitHub advertised zero refs. Local master remains at d30289d; stable branch policy still needs reconciliation. Committed the skill library (751523d), independent lint cleanup (6c567ad) and inventory engine, CLI, schema, tests, packaging and usage (a0f7533).

Ran `.venv/Scripts/python.exe -m pytest -v -rs` after adding SQL, generic migration directory and Liquibase assertions: 9 passed, 1 skipped in 2.27s. Windows denied native symlink creation (1314). `.venv/Scripts/python.exe -m ruff check src tests` returned `All checks passed!`. Repository scan exited 0; missing root exited 1. Next checks: resolve stable branch policy and verify link traversal and clean installation on a capable runner.

## 2026-11-30 — Stage 1 closure and Stage 8 design

Renamed master to main, fast-forwarded d30289d to a8e104b, and pushed main. Remote HEAD and refs/heads/main both resolved to a8e104b748986ec78ff5eed15481c70fc155798c. Stage 1 is complete. Stage 8 design began on a local documentation branch; its runtime and Stage 7 acceptance remain pending.

Added the history design and proposed ADR-006; updated the ADR register, architecture, feasibility, testing and roadmap. Verification scope covers document links, Markdown and the staged change set. Application tests were not run for this documentation task. Locate this design commit with `git log --diff-filter=A -- docs/git-history-engine.md`. Next: review comparison semantics and index retention before implementation.

## 2026-11-30 — Stage 7 local acceptance and Stage 9 Python identity

Local main fast-forwarded to a2b8450. On the feature branch, 5e1b985 fixed inventory AST typing, scoped mypy import overrides to yaml and networkx, and added a Windows junction test. The non-administrator junction run passed. Built impactanalyser-0.1.0-py3-none-any.whl and installed it into a temporary clean venv. From outside the checkout its installed CLI scanned the repository tests (schema 1.0, five files, zero failures). Verified the import came from the venv and removed the temporary directory.

23b7efe consolidated both Python producers on one qualified-ID extractor. Four layout regression cases failed before the change and passed afterward, including nested async methods and three-line shifts. On Windows, `.venv/Scripts/python.exe -m pytest -v -rs` reported 14 passed, 1 skipped in 1.58s (native symlink creation denied, WinError 1314). `.venv/Scripts/ruff.exe check src tests` returned `All checks passed!`; `.venv/Scripts/mypy.exe src/impactanalyser` returned `Success: no issues found in 13 source files`. Next acceptance check: native symlink coverage on a capable runner.

## 2026-12-01 — Stages 2–7 / MVP closeout

Owner approved the [Day-30 scope and contracts](day-30-mvp.md) after independent review and reconciliation of the history comparison response. Updated the architecture, feasibility study, history design and roadmap. Six small-input probes recorded actual parser behavior and warm timings. The breaking-change trace is a design walkthrough. In-memory SQLite checks verified schema v1, duplicate ID rejection, JSON round-trip and expiry; the documented HTTP response matches the stored example. No running API or integrated impact engine was tested.

Stage 3 defers Git-history availability and graph-scale measurements to the respective engines. Stage 7 accepts the previously verified wheel scan and Windows junction; native symlink coverage remains deferred to a capable runner (WinError 1314). ADR-006 remains proposed. Next recommended slice: local Stage 8 revision resolution on a synthetic two-commit repository.

## 2026-12-02 — ClearLedger inventory and Stage 8 local implementation

The inventory fix in 6fe0767 recognizes nested Python application layouts and additional Flyway and Liquibase conventions. Commits 006c9e2 and 21c2ca2 add the read-only Git reader, CLI and incremental SQLite store. Independent review led to stricter executable selection and index path isolation, safer blame parsing, explicit shallow boundaries and stronger report validation.

The product scope includes Stages 1–20. The Day-30 document is the first end-to-end acceptance milestone. Stage 8 remains in progress because the runtime cannot yet derive source-backed symbol queries or dependency events. ADR-006 remains proposed. Next acceptance work includes scoped symbol linking across applications and cold/warm index benchmarking.

Post-review verification on Windows returned `41 passed, 1 skipped in 32.12s` for pytest, `All checks passed!` for Ruff, and `Success: no issues found in 17 source files` for mypy. The skip was native symlink creation (WinError 1314). Windows junctions, linked-worktree index isolation and shallow deepening at an unchanged tip passed.

## 2026-12-02 — Wave 2A / canonical IR and source adapters

Stage 9 completed after round-trip, quoted identifier and evidence checks. Implemented isolated Python, OpenAPI, PostgreSQL, Oracle and migration adapters in 38c666d, 741e528 and 8e82b13. Review fix 89d5fc5 rejects conflicting IR identities and unsupported certainty, preserves reference qualifiers and lexical ownership, corrects OpenAPI locations and categories, masks Oracle alternative quotes and distinguishes migration constraints and downgrade operations. Stage 10 remains in progress pending broader rule and multi-app coverage. Integrated linking and impact output remain downstream.

Post-review Windows run: pytest `74 passed, 1 skipped in 33.24s`, Ruff `All checks passed!`, mypy `Success: no issues found in 24 source files`. The native symlink test skipped with WinError 1314. The junction test passed.

## 2026-12-03 — Wave 2B / adapter acceptance, linking, impact and source history

Fixture commit 4816622 verified all five adapters in a synthetic monorepo. Commit 1d8f841 added dialect-aware linking, scoped Python occurrences and explicit ambiguity. Commit c940d69 added reverse impact traversal and revision comparison. Commit 9325078 added indexed symbol occurrences, dependency lifecycle events and component change frequency.

The independent reviewer identified incorrect table evidence when declarations shared a line. The review ended at the session usage limit. Fix cc18677 matches the declaration by canonical table ID, includes source snippets in coverage diagnostics, rejects unsupported PostgreSQL qualification and verifies a simple Oracle view-to-synonym chain.

The four demo cases passed. Stage 10 completed within the documented extraction subset. Stages 8, 11 and 12 remain in progress. The history index still needs release retention and representative-scale verification. Linking and impact need the remainder of independent review. Broader alteration and SQL binding cases remain outside the verified subset.

A two-commit Windows smoke measurement against one synthetic schema returned identical occurrence and frequency results cold and warm: 2.788 seconds cold and 1.170 seconds warm. This was one run per condition.

Final Windows checks: `.venv/Scripts/python.exe -m pytest -v -rs` returned `94 passed, 1 skipped in 111.38s (0:01:51)`. Native symlink creation skipped with WinError 1314 and the junction test passed. `.venv/Scripts/python.exe -m ruff check src tests` returned `All checks passed!`. `.venv/Scripts/mypy.exe src/impactanalyser` returned `Success: no issues found in 27 source files`.

## 2026-12-03 — Wave 2B / independent review closeout

One read-only reviewer completed the range `b48cb82..9d98a11d194a00f9efb2d800213456805f13490a`. Review used source inspection and focused reproduction probes. Git file deltas and blame remained separate from dependency edges. Indexed dependency events retain source evidence for each available comparison side.

| Finding | Disposition and regression |
|---|---|
| PostgreSQL alias case was compared as raw text. Column alias lists could falsely bind to physical columns. | Fold unquoted aliases independently from quoted qualifiers. Preserve an unresolved boundary for column alias lists. Tested in `test_linked_snapshot.py`. |
| Replacing a table with a same-name view could restore obsolete columns during head replay. | Require a unique relation for a qualified column and suppress replay of obsolete columns in a replacement namespace. Tested in `test_revision_impact.py`. |
| A new or removed application collision could hide a surviving consumer. | Match canonical identity and file occurrence across revisions, accounting for Git-observed renames. Test collisions appearing and disappearing in `test_revision_impact.py`. |
| SQLite accepted arbitrary finding dictionaries. | Validate certainty, confidence and source spans on save and load. Require base and head evidence and reject history-shaped evidence in findings. Verify repository identity on read. Tested in `test_history_index.py`. |
| A CTE output could falsely bind to an underlying table column. | Keep table observations and report nested column lineage as unknown. Tested in `test_linked_snapshot.py`. |
| Unquoted identifier spelling alone triggered alteration findings. | Normalize PostgreSQL identifiers before structural comparison, preserving quoted case. Tested in `test_revision_impact.py`. |
| Relative Python imports failed to resolve within the package. | Resolve package-relative names using the source module, with guards for imports above the package root. Tested in `test_linked_snapshot.py`. |
| The graph may select a longer witness among equally certain complete paths. | Non-blocking. Clarified the deterministic minimax witness contract. Globally shortest equal-certainty paths are deferred. |

The source cache generation advances because linker semantics changed. Stage 12 retains the Stage 8 acceptance dependency, including the open index retention and representative-scale checks.

Fix commit `35d457398cbdb37dd9cf9a4c12b74a8a4958717d` passed the following Windows checks. Stage 11 completed.

- `.venv/Scripts/python.exe -m pytest -v -rs` → `105 passed, 1 skipped in 112.64s (0:01:52)`. Native symlink creation skipped with WinError 1314. The Windows junction test passed.
- `.venv/Scripts/python.exe -m ruff check src tests` → `All checks passed!`
- `.venv/Scripts/mypy.exe src/impactanalyser` → `Success: no issues found in 27 source files`

## 2026-12-04 — Wave 3 / alteration analysis, runtime synthesis and migration planning

The remote checkpoint was verified at `77de889`. Local Wave 3 incorporates
`9be3434` for ClearLedger and verification logging. Commits `743a7b1`, `67114fa`
and `0228e94` implement alteration analysis, bounded runtime synthesis and phased
migration planning and verification, respectively.

Independent review covered the full Wave 3 implementation through `0228e94`.
Fix commit `85a469e` includes regressions for direct snapshot ALTERs, dialect selection
and Oracle MODIFY, and distinguishes fresh source comparison from operational
verification. Text synthesis now reports certainty, coverage and diagnostic counts.
Provider transport cancellation remains the responsibility of the trusted provider.

Final logged checks returned `148 passed, 1 skipped in 113.17s (0:01:53)`,
`All checks passed!`, and `Success: no issues found in 33 source files`.
ClearLedger inventory passed. Native symlink creation skipped with WinError 1314.
Stages 12–14 retain their upstream acceptance gates, beginning with Stage 8.
Complex migration statements and deployment behavior remain outside verified coverage.

## 2026-12-04 — ClearLedger revision comparisons

The read-only baseline returned zero findings across all four branches. Commit
`7a70ecf` infers migration dialects, replays supported schema operations, and
adds Oracle source references and dynamic boundaries. Commit `f1ac4a3` resolves
Python SQL literals and constants, qualifies ORM mappings, preserves cross-schema
ambiguity and improves scanner routing and root inference.

Independent review against `288ca0b..f1ac4a3` identified unsafe replay of
conditional Alembic operations and Flyway undo files, incorrect repeatable order,
ambiguous Alembic ancestry, false additive proof from an unknown column factory,
imprecise embedded SQL line mapping, dialect conflicts routed to PostgreSQL, and
silent loss of unsupported join projections. The follow-up fixes add regression
coverage. The reviewer returned findings before the session usage limit ended
the review. The orchestrator verified the fixes and reran the acceptance checks.
Live verification also exposed a synonym replay gap. Qualified Oracle synonyms
now carry inferred impact from changes to the table contract they expose.

Stage 12 remains in progress under the existing Stage 8 dependency. Replay
covers supported static operations and leaves unresolved configuration,
procedural SQL and external database dependencies as diagnostics.

Review fix `74f86bb` passed the full logged checks. pytest reported
`172 passed, 1 skipped in 115.59s (0:01:55)` with the native Windows symlink
skip (WinError 1314). Ruff reported `All checks passed!`. mypy reported
`Success: no issues found in 35 source files`.

The final read-only ClearLedger comparisons against main returned 17 removal
findings, zero additive findings and one safe addition, three account-cleanup
findings with zero confirmed matches for the ambiguous query, and nine inferred
Oracle fee findings. The fee report contains view, synonym and anchored package
dependencies plus all four requested dynamic SQL and DB-link markers.

## 2026-12-04 — Wave 3 / ClearLedger workflow follow-up

Commits `a6283f8` and `1cb5e63` add grounded diagnostic citations to offline
synthesis and scope additive planning to positively verified changes. Diagnostics
remain manual gates. Regenerate older synthesis artifacts for reports with
diagnostics so their citations satisfy the current grounding contract.

Independent review of `4a50c07..1cb5e63` reproduced surviving findings masked
by partial coverage. Verification now checks findings before coverage triage.
The additive exception requires typed migration-reference provenance and
verification preserves gate citations. Stages 13 and 14 retain their upstream
acceptance gates.

Fix `b80e543` passed pytest with `176 passed, 1 skipped in 114.59s
(0:01:54)`. Native Windows symlink creation skipped with WinError 1314.
Ruff reported `All checks passed!`. mypy reported
`Success: no issues found in 35 source files`.

All four ClearLedger CLI workflows passed structural preflight. Removal,
Oracle settlement and ambiguous cleanup selected phased plans. Invoice
metadata selected the additive plan with its unresolved diagnostics still
gated. All four remained in manual review with post-step evidence pending.

## 2026-12-05 — Wave 4 / FastAPI and Streamlit

Commit `25b27c5` introduced the shared comparison service, stored reports,
versioned HTTP endpoints and witnessed blast-radius paths. Commit `d16f158`
added the dashboard and loopback launchers. The legacy HTTP lookup preserves
the original CLI report payload.

The independent review of `dadbe29..d16f158` found that downstream inference
could color a confirmed graph consumer incorrectly, malformed hop paths could
pass archive validation, stored enrichments could change on reload, and the
dashboard accepted a UUID spelling rejected by HTTP. Regression tests cover
the fixes. New service reports persist enrichment atomically. Legacy reports
can display without a graph, and older option-only reports regenerate their
enrichments.

Live ClearLedger removal yielded 17 findings, 19 graph nodes, 17 edges and
17 paths, with 197 in-scope gates and 201 baseline gates. The additive branch
yielded zero findings, one safe addition, one in-scope gate and 391 baseline
gates. AppTest loaded both stored reports without runtime exceptions. Both
loopback launch targets returned HTTP 200 on their health endpoints.

Stage 15 remains in progress under the Stage 12 and Stage 14 acceptance
dependencies.

Review fix `0044e96` passed final checks. pytest reported
`188 passed, 1 skipped, 1 warning in 135.47s (0:02:15)`, including the
ClearLedger inventory test. Native Windows symlink creation skipped with
WinError 1314. Starlette reported its HTTPX TestClient deprecation warning.
Ruff reported `All checks passed!`. mypy reported
`Success: no issues found in 42 source files`.

## 2026-12-05 — Stages 10–15 / Callable and behavioral impact

`120f9b8` added source-backed Python and Oracle caller graphs, caller lookup,
and inferred callable-body review. `28a41d0` linked changed static DML writes
to surviving readers and their callers with separate head writer evidence.
`f900e8b` added evidence-backed Python signature compatibility.
`6a00fe8` integrated the finding types and caller lookup with the report
archive, grounded synthesis, migration planning, HTTP API, Streamlit, and
the user guide.

Independent review covered `c879188..6a00fe8`. Fix `ea6fc87` corrected
Python declaration order and receiver shadowing, Oracle private member
visibility and view calls, SQL reader identity across formatting changes,
inert Python SQL reader classification, lost alternate reader paths, missing
head-only incompatible calls from surviving functions, and the archived
behavioral certainty ceiling. Regressions cover each case.

The complete suite at `ea6fc87` ran with
`.venv/Scripts/python.exe -m pytest -v -rs` and returned
`242 passed, 1 skipped, 1 warning in 148.26s (0:02:28)`, including the
ClearLedger inventory. Windows symlink creation skipped with WinError 1314.
Starlette reported its existing HTTPX TestClient deprecation warning.
`.venv/Scripts/python.exe -m ruff check src tests` returned
`All checks passed!`. `.venv/Scripts/mypy.exe src/impactanalyser` returned
`Success: no issues found in 48 source files`.

Read-only ClearLedger comparisons against `main` reported 23 removal
findings (19 confirmed, 4 inferred), zero findings and one safe invoice
metadata addition, three account-cleanup findings with zero confirmed matches
at the ambiguous unqualified reference, and 13 inferred Oracle settlement
findings with dynamic SQL and both DB links still gated. Main vs main had
zero findings and zero additions. Caller lookup found four Python callers
and five Oracle callers. ClearLedger remained clean at `8743074`.

Runtime dispatch, unknown Oracle overloads and DB links, and dynamic SQL
remain coverage boundaries. Behavioral evidence identifies potential effects
and requires manual validation. Continue with Wave 5 quality engineering.

## 2026-12-07 — Feature Wave A / language scope and ML lifecycle

Commits `9381a98`, `9c9a294`, `78f9102`, and `6859700` added the
language registry and committed-tree profiler, static ML adapters, inferred
training–serving skew and ML rollout checks, and the profile API and dashboard
controls. Language filters mark excluded supported files as partial scope.
Report storage retains v1 compatibility.

Independent review of `f8dac06..6859700` reproduced false SQL links from
shadowed Python imports, false skew on coordinated edits with different
assignment shapes, nested YAML misclassification, commented dbt references,
and missing serving-local evidence. Commit `343277b` covers each correction
with regressions. Focused pytest returned `10 passed in 54.88s`.
The complete `pytest -v -rs` run returned
`256 passed, 1 skipped, 1 warning in 258.25s (0:04:18)`. The Windows
symlink test skipped with WinError 1314 and Starlette emitted its HTTPX
TestClient deprecation warning. Ruff returned `All checks passed!`.
Mypy returned `Success: no issues found in 53 source files`.

ClearLedger fixture branches are `ml-main` at `64b5140`,
`feature/ml-drop-risk-tier` at `ac2aff4`, and
`feature/ml-training-serving-skew` at `91a53ba`. The profile detects
Notebook, dbt SQL, Feature Store and ML Config only on the ML baseline.
The drop comparison returned 25 impacts, 14 confirmed and 11 inferred.
The training-only change returned one inferred skew finding. AppTest
rendered the drop report and its dynamic language list without exceptions.
Original branch tips were preserved and the ClearLedger checkout is clean.

Static analysis does not validate runtime feature distributions, model
artifacts, dynamic notebooks, or arbitrary dbt templates. Continue with the
Wave 5 quality gates.

## 2026-12-11 — Feature Wave B / Polyglot static analysis

`c6d414e` added MySQL and SQL Server T-SQL extraction, migration replay,
and read/write impact. `da2bcbe` added TypeScript and JavaScript extraction,
caller and signature impact, and SQL and OpenAPI links. `ae6d78a` added
Java overloads, JPA mappings, native SQL, and Spring endpoint links.
`67fbcf1` integrated the new families into the dashboard and grounded
synthesis. Report storage remains at v1.

Independent review covered `aa2856d..67fbcf1`. Commit `d1cc103` added
regressions and fixes for Java dispatch certainty and overload replay,
imported TypeScript class receivers, database client provenance, Java
method-local SQL constants, bracket and remote T-SQL name routing, and
native column nullability. Source edits to existing migration files remain
review gates under the existing migration policy.

`.venv/Scripts/python.exe -m pytest -v -rs` returned
`300 passed, 1 skipped, 1 warning in 241.04s (0:04:01)`, including the
read-only ClearLedger inventory test. The Windows symlink test skipped
with WinError 1314 and Starlette reported its HTTPX TestClient deprecation.
`.venv/Scripts/python.exe -m ruff check src tests` returned
`All checks passed!`. `.venv/Scripts/mypy.exe src/impactanalyser` returned
`Success: no issues found in 56 source files`. The guide check validated
13 local documentation links and anchors.

ClearLedger fixture branches are `polyglot-main` at `d7870e8`,
`feature/polyglot-drop-risk-tier` at `f411684`, and
`feature/polyglot-java-ts-and-sql-break` at `496611d`. The first comparison
returned 35 findings (15 confirmed, 20 inferred), spanning PostgreSQL,
Python, Java/Spring, OpenAPI, TypeScript and ML. The second returned one
confirmed Java signature break and two inferred SQL schema impacts.
Caller lookup found one direct Java site and two TypeScript callers
(one direct and one transitive). AppTest rendered the first report with
the detected language selector. The original four branches, both ML
branches, and the no-change control retained their expected finding
counts. ClearLedger remained clean on `main` at `8743074`.

Static coverage remains partial for dynamic dispatch, reflection,
computed SQL, Prisma model calls without mappings, and cross-server SQL.
Continue with the Wave 5 quality gates.

## 2026-12-11 — Feature Wave C / Preview and release workflow

`2a2c40d` added working-tree previews to the history engine, CLI, API, and
dashboard. `7f00726` added SQLite gate sign-offs and release preflight
verification. `8292034` added bounded evidence diffs and HTML and Markdown
reports. `d584c40` added versioned CI merge decisions and SARIF output.

A separate local review covered `0c19ab2..d584c40`. Commit `3ed0370`
verified opened file handles remain in the checkout, refreshed gate badges
and readiness after ref changes, and kept scope exclusions and global
analysis gaps from passing release preflight. The review ran sequentially
in the same Codex session. `59680ed` added the release-signoff notice to
the preview JSON contract and verified parity across the CLI and HTTP API.

`.venv/Scripts/python.exe -m pytest -v -rs` returned
`310 passed, 1 skipped, 1 warning in 227.55s (0:03:47)`. The skip was
Windows native symlink creation with WinError 1314. The warning was
Starlette's HTTPX TestClient deprecation.
`.venv/Scripts/python.exe -m ruff check src tests` returned
`All checks passed!`. `.venv/Scripts/mypy.exe src/impactanalyser` returned
`Success: no issues found in 65 source files`. A disposable checkout
verified the installed CLI's gate sign-off command and external archive.

The read-only ClearLedger polyglot comparison retained 35 findings, 15
confirmed and 20 inferred. The strict CI policy reported partial coverage,
confirmed findings and unapproved gates. Evidence context and both report
exports were available. On clean ClearLedger `HEAD`, the working-tree
preview reported zero changed sources and zero findings. ClearLedger
HEAD, index and status were unchanged. The running Streamlit Agent API
rendered the preview banner and both downloads. The public OASIS JSON
schema validated a synthetic SARIF 2.1.0 finding.

The [workflow guide](user-guide/workflow-governance.md) documents local
operator identities, partial coverage, report transfer and CI setup.
Hosted branch protection is configured by the consuming CI environment.
Continue with the Wave 5 testing and release quality gates.

## 2026-12-11 — Stage 8 closure and Wave 5 local release hardening

`47e45fc` verified history lifecycle queries, incomplete source coverage,
expiration cleanup, cold rebuild and future schema refusal. `521dfa5`
added the seven-case CLI/API/Streamlit parity matrix and moved Starlette
tests to HTTPX2. `f7d6bad` added release boundary regressions, recorded
scale measurements and accepted ADR-006. `26a9543` added multi-platform
CI, tagged package verification, isolated wheel smoke and maintenance
procedures. The workflow definitions passed actionlint 1.7.12
(`test-logs/20261211T171925Z-01b95907.log`).

Independent Stage 18 review covered the integrated tree at
`26a95434eec0206bb281d1345e5a8a23386b169b`. The reviewer traced
application, adapter, analysis, storage, presentation and release surfaces
and reproduced risks by static inspection. The review fixes:

- Bound OpenAPI alias hashing and report partial inference for cyclic or
  oversized contract graphs.
- Refuse executive and SARIF output under nested checkouts or separate Git
  metadata connected to the scan.
- Preserve omissions as partial coverage in sparse previews and retain
  actual working-tree deletions.
- Keep immutable encoding and binary gaps in the cache, retry missing Git
  objects, and move source observations to a new generation.

The non-blocking unsupported-family observation is documented in the
[workflow guide](user-guide/workflow-governance.md). The CI policy retains
its supported-analysis scope. A stricter unsupported-change rule remains
a separate policy decision.

Final verification at `c00d080`:

| Check | Result | Local log |
|---|---|---|
| `.venv/Scripts/python.exe -m pytest -v -rs` | 328 passed, 1 skipped in 335.36s (0:05:35), zero warnings. The native symlink fixture skipped with WinError 1314. | `test-logs/20261211T173735Z-67fccfbb.log` |
| `.venv/Scripts/python.exe -m ruff check src tests` | All checks passed! | `test-logs/20261211T173732Z-312bb68e.log` |
| `.venv/Scripts/mypy.exe src/impactanalyser` | Success: no issues found in 65 source files | `test-logs/20261211T173732Z-4aba94c2.log` |
| Isolated wheel and sdist | Fresh install and pip check passed. Version, inventory, profile, callers, history, CI/SARIF, FastAPI and Streamlit smoke checks passed. Temporary environment removed. | `test-logs/20261211T173737Z-02f6616f.log` |
| ClearLedger | Nine comparisons, three profiles and four caller lookups matched expectations. CI gate returned the expected blocking result and emitted SARIF 2.1.0. ClearLedger main stayed at `8743074` with unchanged index and clean status. | `test-logs/20261211T173732Z-6971659c.log` |

The [security and performance record](security-and-performance.md) includes
post-review benchmark timings, workload bounds and exact log paths.

Hosted GitHub Actions execution on Windows, Linux and macOS, native
Windows symlink privileges, release deployment approval and the first
maintenance cycle remain open. The [roadmap](roadmap.md) keeps the
corresponding acceptance stages in progress.

## 2026-12-11 — Hosted CI on the Wave 5 checkpoint

Pushed the approved `main` commit `7e7f0e2` and monitored
[GitHub Actions run 48840349992](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48840349992).
Both hosted Windows jobs passed Ruff, mypy and pytest with warnings treated
as errors. Python 3.12 reported `328 passed, 1 skipped in 165.65s (0:02:45)`.
Python 3.15 reported `328 passed, 1 skipped in 148.54s (0:02:28)`.
The single hosted Windows skip on each job was for the unavailable sibling
ClearLedger checkout. Both jobs passed the native directory symlink loop and
the Windows junction tests. The archived logs are available for
[Python 3.12](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48840349992/artifacts/16553896827)
and [Python 3.15](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48840349992/artifacts/16553428945).
On the local Windows checkout, the targeted
recheck passed the junction and skipped the native symlink with WinError 1314
(`test-logs/20261211T174902Z-39e21073.log`).

Linux and macOS stopped at mypy before pytest on both Python 3.12 and
3.15. The workflow concluded with failure.
The inspected Linux 3.12 and macOS 3.15 artifacts report two
`attr-defined` errors in `history/working_tree.py` for
`ctypes.WinDLL` and `msvcrt.get_osfhandle`. A local Linux-target mypy
run reproduced both diagnostics (`test-logs/20261211T175226Z-5e432fe3.log`).

The [hosted clean-wheel job](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48840349992/job/150178306520)
stopped before the build. The smoke script imports
a Git helper from the history benchmark, whose module-level imports require
ImpactAnalyser to already be installed. The follow-up is to isolate the helper
and rerun the matrix after narrowing the Windows-only typing branch. The
roadmap keeps Stages 16–20 in progress. The captured artifact summaries
are in `test-logs/20261211T175523Z-084c4a33.log`. No tag or deployment
was created.

## 2026-12-12 — CI portability and isolated wheel verification

Commit `2722684` uses a platform guard that mypy understands for the
Windows handle API, preserving the existing confinement check. It also
moves the disposable Git fixture helper into a standard-library-only
module so the clean-wheel builder can start without ImpactAnalyser.

- Ruff returned `All checks passed!` for `src tests scripts`
  (`test-logs/20261211T185545Z-07141756.log`).
- Mypy with `--platform win32`, `--platform linux`, and `--platform darwin`
  returned `Success: no issues found in 65 source files` on each target
  (`test-logs/20261211T185545Z-20f5ad56.log`,
  `test-logs/20261211T185643Z-67e663e3.log`,
  `test-logs/20261211T185751Z-73d4bfc9.log`).
- A fresh Windows builder containing only the build tools created a wheel
  and sdist, installed the wheel separately, and passed the entry-point,
  FastAPI, Streamlit and SARIF smoke checks. Both temporary environments
  were removed (`test-logs/20261211T185610Z-3460315e.log`).
- A sandboxed pytest run passed 325 tests. Its two shallow-clone failures
  and junction skip were rechecked with normal Windows temporary paths.
  All three passed (`test-logs/20261211T185545Z-221a92cc.log`,
  `test-logs/20261211T190521Z-ab3c0d29.log`).

Pushing `main` started
[GitHub Actions run 48854533600](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48854533600).
The strict local rerun finished with `328 passed, 1 skipped in 404.41s (0:06:44)`.
The native directory symlink test skipped locally with WinError 1314
(`test-logs/20261211T190459Z-0c5e345e.log`). Both hosted Windows jobs had
already passed the native symlink regression in the prior run.

The first attempt for `2722684` passed Windows, Linux and clean-wheel
smoke. GitHub cancelled the two macOS jobs after failing to allocate runner
capacity. The retry passed macOS 3.12 and 3.15 and the run finished with
all seven jobs successful. Stage 16–18 release acceptance is complete.
Stage 19 awaits tagged verification and deployment approval, and Stage 20
awaits a maintenance cycle. No tag or deployment was created.
[Successful attempt 3](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/48854533600/attempts/3)
(`test-logs/20261212T080059Z-76360e20.log`).

## 2026-12-12 — Caller and source search

The earlier wildcard and identifier implementation existed on
`codex/caller-wildcard-search`. The dashboard now exposes it on the
current codebase alongside regular-expression and literal search.
The new endpoint reuses the repository scope guard. Search reads
committed source and bounds results, bytes and regex match time.
Identifier mode matches Python name tokens without matching strings
or comments.

The search and dashboard tests returned `16 passed in 68.58s`, with
warnings treated as errors. Ruff returned `All checks passed!`, and
mypy found no issues in 66 source files
(`test-logs/20261212T080346Z-01d4a5dd.log`,
`test-logs/20261212T080346Z-5cd6da0a.log`,
`test-logs/20261212T080346Z-886e271d.log`).

A disposable Streamlit server found 35 Python identifier lines and
78 regular-expression matches for `risk_tier_code` on ClearLedger
`main` and then shut down. ClearLedger status stayed clean
(`test-logs/20261212T080737Z-d4e40fc2.log`,
`test-logs/20261212T080800Z-f8316f50.log`).

## 2026-12-12 — Automatic repository ref discovery

`eb85213` added bounded branch, remote-tracking ref and tag discovery through
the isolated Git reader, CLI and API. `6a8aad3` added searchable dashboard
selectors and custom commit expressions for comparison and caller lookup.
The selectors send qualified Git names to distinguish refs in different
namespaces. Remote-tracking results come from local metadata.

The read-only ClearLedger check displayed all 12 local branches in each
selector and refreshed the notebook language profile when the target
changed to `ml-main`. ClearLedger remained on `main` at `8743074` with
empty status (`test-logs/20261212T083647Z-c4d25bd2.log`).

A separate review pass found that comparisons still enumerated refs to
record branch provenance. The follow-up uses an exact lookup and exercises
branch and tag collisions, remote refs and relative commit selectors. The
dashboard tests also verify that moving a selected branch refreshes its
language profile. Git history and ref discovery returned
`13 passed in 81.56s (0:01:21)`
(`test-logs/20261212T084319Z-e0f21411.log`).

## 2026-12-13 — Stage 15 dashboard evidence review

Finding details now show numbered, report-local evidence citations. The risk
brief can open the exact saved finding, evidence span or diagnostic. Source
context distinguishes location order from evidence order. Removal findings and
structural preflight now display guidance on what to verify next.

Dashboard AppTest returned `13 passed in 42.44s`
(`test-logs/20261213T071937Z-3c9abefe.log`). Ruff passed and mypy reported
`Success: no issues found in 67 source files`
(`test-logs/20261213T071936Z-93275e67.log`,
`test-logs/20261213T071937Z-65d1e133.log`).

## 2026-12-14 — v0.1.0 release and first maintenance baseline

An independent read-only review of `26a9543..ce74a5f` checked Git ref
discovery and provenance, dashboard branch selectors, and citation
inspection for correctness, trust boundaries, and platform behavior.
The fix preserves discovery when Git returns a non-UTF-8 ref, distinguishes
an actual branch named `HEAD` from Git's special `HEAD`, and withholds
branch provenance for ambiguous bare selectors even when the tag and
branch share a commit. The independent follow-up reviewed the regression
cases and found no remaining release blocker. The citation inspector
resolves bounded indices within the stored report and renders text.

The verified release candidate was
`aa1531ec766ae5b5696b8f58c055cd4f44846ba4`. Local results for its tree:

| Check | Result | Local log |
|---|---|---|
| mypy `--platform win32` | Success: no issues found in 67 source files | `test-logs/20261214T142208Z-0c5d5917.log` |
| mypy `--platform linux` | Success: no issues found in 67 source files | `test-logs/20261214T142310Z-d754ca66.log` |
| mypy `--platform darwin` | Success: no issues found in 67 source files | `test-logs/20261214T142411Z-59ff27dd.log` |
| Ruff | All checks passed! | `test-logs/20261214T142509Z-7403bf89.log` |
| pytest | 343 passed, 1 skipped in 402.65s (0:06:42). Local Windows symlink creation required an unavailable privilege (WinError 1314). | `test-logs/20261214T142213Z-521b6e18.log` |

All seven jobs passed in the [candidate CI run](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/49309477056):
Windows, Linux and macOS on Python 3.12 and 3.15, plus Linux clean-wheel smoke.
The annotated `v0.1.0` tag peels to the same candidate SHA on origin.
The [tagged package workflow](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/49318350329)
passed and uploaded the [verified distribution artifact](https://github.com/Mangaldeep-Singh/ImpactAnalyser/actions/runs/49318350329/artifacts/16767817983).
Monitoring logs are `test-logs/20261214T142939Z-48dc63e5.log` and
`test-logs/20261214T151122Z-d2e44d6e.log`.

For the initial maintenance baseline, the legacy SQLite v1 archive and current
preview report compatibility fixture passed on the tagged tree, as did the
read-only ClearLedger inventory test (`2 passed in 6.14s`,
`test-logs/20261214T151308Z-fe0f1772.log`). ClearLedger remained on `main` at
`8743074` with an empty status. The GitHub issue tracker returned zero open
issues at closeout. Future regressions use the version, platform, revision pair,
coverage, and finding or diagnostic ID capture process in
[Maintenance and release procedures](maintenance.md). The tag, green CI run,
and package artifact establish the release reference for subsequent checks.
