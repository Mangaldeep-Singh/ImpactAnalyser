# ImpactAnalyser complete user manual

Use this manual to run a local comparison, trace a finding to source, and decide what to verify before merging. The [guide index](README.md) links to the shorter walkthroughs. The controls and contracts below describe the current CLI, FastAPI, and Streamlit implementation. Screenshots show earlier captured revisions.

1. [What ImpactAnalyser does and how it works](#1-what-impactanalyser-does-and-how-it-works)
2. [Feature and language reference](#2-feature-and-language-reference)
3. [Installation, launch, CLI, and API](#3-installation-launch-cli-and-api)
4. [Streamlit dashboard](#4-streamlit-dashboard)
5. [Exported artifacts and CI decisions](#5-exported-artifacts-and-ci-decisions)
6. [Verified ClearLedger comparisons](#6-verified-clearledger-comparisons)

## 1. What ImpactAnalyser does and how it works

ImpactAnalyser compares local source revisions and shows existing code that may be affected by a proposed change. It identifies the changed target, the surviving consumers, and the source evidence for the dependency path. Use it before changing a column, retiring an API, altering a callable, or reviewing a writer that can affect readers.

1. **Capture inputs.** A committed comparison resolves an effective Git merge base and a head ref. A working-tree preview compares a base ref directly against saved files on disk, including tracked changes and eligible untracked files. It records a fingerprint and leaves the Git checkout, index and refs intact.
2. **Parse statically.** Isolated adapters read supported code, SQL, migrations, contracts and ML artifacts. They emit source spans, local relationships, unresolved references and diagnostics. The engine never executes scanned code, notebooks, SQL, migrations or Git hooks, and makes no production database connection.
3. **Build the intermediate representation.** Versioned, typed records give observations canonical IDs, locations and evidence. A source occurrence can distinguish two applications that declare the same canonical name. Git commit and blame provenance stays separate from source dependency evidence.
4. **Link and traverse.** The resolver matches references by dialect, namespace and available application scope. It leaves ambiguous references unresolved. The reverse dependency graph starts at a changed target and follows evidenced paths to consumers. Revision comparisons check surviving references at head.
5. **Classify and store.** Findings combine the change, consumer, rule, spans and certainty. A path is limited by its weakest hop. The optional history index and report archive use SQLite outside the scanned checkout. The API and dashboard store reports and can record revision-bound review decisions.
6. **Explain and plan.** Offline synthesis consumes bounded structured evidence and validates citations and certainty. The planner suggests additive or phased rollout steps and checks. A preflight result concerns the report and its evidence. Engineers perform operational validation and execute rollout steps in their own controlled environment.

### Canonical IDs

| Scheme | Example and interpretation |
|---|---|
| `pg://` | `pg://billing/invoices/table` or `pg://billing/invoices/column/status_code`. PostgreSQL folds unquoted names to lowercase and preserves quoted case. |
| `oracle://` | `oracle://CORE_LEDGER/SETTLEMENTS/column/ExternalRefId` preserves the case of the quoted column. Unquoted names fold uppercase. Package members extend the package ID, such as `oracle://CORE_LEDGER/PKG_AUDIT_LOGGER/package_body/procedure/LOG_EVENT`. For lookup you can also use the qualified Oracle name `CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT`. |
| `mysql://`, `tsql://` | `mysql://reporting/Summary/column/Amount` and `tsql://dbo/Treasury/table`. The engine preserves spelling where server collation or MySQL filesystem rules are unknown. |
| `py://` | `py://merchant_api.services:InvoicingService.get_exposure`. The module and qualified definition identify the symbol. File and line identify its evidence. |
| `java://` | `java://example.RiskService#assess(String)`. Class IDs omit the method suffix. Descriptors distinguish overloads where available. Use the exact ID reported by the analyzer. |
| `ts://`, `js://` | `ts://merchantApi:fetchMerchantExposure` and `js://client:fetchData`. The adapter derives the module and qualified name from the source. |
| `api://` | `api://GET:/api/v1/risk/{merchantAccountId}` identifies an operation. Component schemas use a separate form, such as `api://schema/Merchant`. |
| `ml://` | `ml://config/path%2Fpipeline.yaml` illustrates a kind plus encoded, case-sensitive identity components. The actual components depend on the artifact. |

### Certainty, coverage, and scope

| Label | Meaning and next action |
|---|---|
| `confirmed` | Supported source proves the reported relationship or static incompatibility. Inspect the rule and fix or verify the cited consumer. |
| `inferred` | Source supports a plausible relationship or behavioral effect. Verify assumptions in tests. Body-change reviews, write-to-read findings, and training-serving skew are capped at inferred. |
| `unknown` | Static evidence leaves a blind spot, such as dynamic SQL or unresolved dispatch. Collect additional evidence or route the question to a reviewer. |
| `complete` / `partial` | Coverage of the supported analysis. Partial coverage can follow exclusions, parse failures, missing objects, scope filtering or unsupported constructs. Even a complete report describes static analysis of supported inputs. Check the repository profile separately for recognized unsupported families. |
| Changed scope / baseline | Changed-scope diagnostics concern the changed or impacted scope, including applicable global gaps. Baseline diagnostics describe other repository coverage issues. Both are visible. Only relevant gates participate in the current review decision. |

Confidence is a separate score on a finding. For example, a confirmed downstream dependency reached through an inferred link still yields an inferred path. Zero findings means the available evidence produced none. Review coverage and manual gates before interpreting zero as clearance.

## 2. Feature and language reference

The profile returns family keys and counts for the selected commit. Start with the whole supported scope and narrow it only when you intend to explore a subset. The following summarizes the supported static patterns.

| Family | Evidence you can expect and coverage limits |
|---|---|
| PostgreSQL SQL (`postgresql`) | Table/view declarations, columns, DDL, selected DML/joins/CTEs, and qualified references. Ambiguous unqualified objects stay unresolved. |
| Oracle PL/SQL (`oracle_plsql`) | SQL and package/procedure sources, including `.pks`, `.pkb`, and `.pls`. Tables, views, synonyms, triggers, package members and supported static calls and type references. Dynamic SQL, remote DB links and unsupported grammar produce diagnostics. This is a conservative parser. |
| MySQL (`mysql`), SQL Server T-SQL (`tsql`) | Dialect-routed schema, views, supported migration DDL, reads and writes. Dynamic SQL and remote references can remain unknown. Dialect clues and paths guide routing. |
| Migrations (`migrations`) | Alembic Python, Flyway SQL and Liquibase changelogs or formatted SQL. Replay is an evidence model of recognized forward operations such as add, drop, rename, alter and view changes. Unsupported or dynamic operations require review. |
| Python (`python`) | Definitions, imports, signatures, static calls, SQLAlchemy mappings and selected mutations, embedded SQL and static HTTP patterns. Dynamic dispatch or SQL is a blind spot. |
| Java (`java`) | Classes and method overloads, supported calls, JPA mappings, Spring HTTP annotations and statically visible SQL. Reflection, dynamic expressions, and unsupported JPQL can need review. |
| TypeScript and JavaScript (`typescript`, `javascript`) | Static definitions, imports, calls, parameters, HTTP requests, selected ORM mappings and embedded SQL. Dynamic URL, SQL and call targets can remain unknown. |
| OpenAPI (`openapi`) | OpenAPI 3 YAML/JSON operations, schemas and property/reference observations. Malformed or unsupported specifications and unresolved refs produce gaps. |
| Jupyter Notebook (`notebook`) | JSON code cells feed static Python and ML rules. Evidence uses `path.ipynb#cell-N:line`; the line is within the cell. Magics may be isolated with `ml.notebook_magic`. Malformed notebooks are isolated. |
| DataFrame and feature pipelines | Recognized SQL loads, literal column selections, feature lists and supported transforms. Provenance or a unique match can infer an upstream column. Dynamic and ambiguous lists need review. |
| Feature Store (`feature_store`), dbt SQL (`dbt`), ML configuration (`ml_config`) | Feast-style features and views, supported dbt `ref()`/`source()` patterns, and ML-shaped YAML/JSON pipeline configs. Static links focus on the observed artifacts; the engine performs no training or serving. |

| Engine | How to use the result |
|---|---|
| Schema and contract replay | Inspect removed, renamed or altered declarations against surviving readers, ORM fields, views, API consumers or other linked symbols. Inspect the evidence for a safe addition separately. |
| Call graph and callable changes | Trace direct and transitive callers, including supported Python-to-Oracle and cross-layer links. Removing a callee can break a surviving caller. A substantive body change prompts an inferred behavioral review. |
| Signature compatibility | Python, Java, TypeScript and JavaScript rules compare supported signature and call shapes. A proven incompatible call can be confirmed. Indirect or unpacked calls may remain inferred; safe compatible changes need no break finding. |
| Write-to-read behavior | A new or changed write can affect surviving readers of the written table or column and their callers. Check writer operation, predicates and reader assumptions. This is a review prompt, even when a specific write is proven. |
| ML training-serving skew | Compare paired training and serving evidence when a feature or transform changes on one side. The finding is inferred; verify feature order, types, transforms and artifact compatibility before release. |
| Git intelligence | Commit inspection, parent-relative file changes, blame, reachable history and change frequency. Source-backed symbol queries add occurrences and dependency lifecycle events where evidence is complete. SQLite makes repeated queries incremental and can prune expired reports. Shallow or unavailable history can be partial. |
| Governance | Persist sign-offs against the same report, repository, effective base and head. Decisions append to an audit log; moved refs can make them stale. Working-tree previews cannot receive release sign-off. |
| Evidence and sharing | Inspect bounded context and base/head diff, download offline HTML or Markdown, or export SARIF 2.1.0. A deterministic CI policy can block a merge. See [section 5](#5-exported-artifacts-and-ci-decisions). |

## 3. Installation, launch, CLI, and API

Use PowerShell 7, Python 3.12 or newer, and Git on PATH. Install from the checkout:

```powershell
Set-Location 'D:\Build_with_codex\ImpactAnalyser'
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dashboard]'
$ia = '.\.venv\Scripts\impactanalyser.exe'
$repo = 'D:\Build_with_codex\ClearLedger'
& $ia version-info
& $ia scan $repo --format json
```

In **each** service terminal, set the workspace scope and a store outside scanned checkouts. Run one launcher per terminal.

```powershell
Set-Location 'D:\Build_with_codex\ImpactAnalyser'
$env:IMPACTANALYSER_REPOSITORY_ROOT = 'D:\Build_with_codex'
$env:IMPACTANALYSER_STORE_DIR = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\reports'

# FastAPI terminal
& .\.venv\Scripts\impactanalyser.exe serve --port 8000

# Streamlit terminal, after setting the same environment
& .\.venv\Scripts\impactanalyser.exe ui --port 8501
```

Open [Streamlit](http://127.0.0.1:8501/), [Swagger UI](http://127.0.0.1:8000/docs), or [API health](http://127.0.0.1:8000/v1/health). Both launchers bind to loopback. Use **Ctrl+C** to stop them. The API root `/` returns 404. If a sibling repo is outside the allowed scope, restart the process with its parent workspace as `IMPACTANALYSER_REPOSITORY_ROOT`; the default is the process working directory. If the launcher is missing in a new terminal, check the checkout path and virtual environment installation.

### CLI reference

Prefix each command with `impactanalyser` or `& $ia`. Where available, `--format` accepts `text` (default) or `json`, except `export`. Use `--help` at the root, group, or command. The root offers Typer's `--install-completion` and `--show-completion`.

| Command and arguments | Command-specific flags and result |
|---|---|
| `version-info` | Prints installed version. |
| `scan PATH` | `--format`, repeatable `--exclude NAME`, `--max-bytes N` (default 2,000,000, minimum 0). Reports inventory, skips and parse failures. |
| `scan-python PATH` | `--root PATH`. Outputs JSON definitions. Omit root to infer context from the file. Invalid root, missing/unreadable file or syntax error exits 1. |
| `oracle-coverage` | Emits the adapter's coverage declaration as JSON. |
| `refs REPO` | `--format`. Lists the current branch, HEAD SHA, suggested base, local branches, remote-tracking refs, and tags from a local checkout. |
| `profile REPO` | `--ref REF` (default `HEAD`), `--format`. Counts families and skipped files at a committed revision. |
| `callers SYMBOL` | Required `--repo PATH`; `--ref REF` (default `HEAD`), `--format`. JSON includes direct sites and transitive paths. Text prints caller paths with evidence locations. |
| `history compare [HEAD]` | `--repo PATH` (default `.`), `--base REF` (default `main`), `--format`, `--index PATH` to persist, `--working-tree` / `--no-working-tree` (default committed), `--languages KEYS` (comma-separated or repeatable). Supply a positional head ref or enable working-tree mode without a head. |
| `history commit SHA` | `--repo PATH` (default `.`), `--parents first\|all` (default `first`), `--format`, `--blame PATH`. SHA accepts a resolvable ref. Blame attributes lines of a repository-relative file. |
| `history query` | `--repo PATH` (default `.`), `--ref REF` (default `main`), `--path PATH`, `--format`, `--index PATH`, `--since DATETIME` (inclusive), `--until DATETIME` (exclusive), `--symbol ID`. Queries reachable file changes or source symbol history. |
| `history prune` | Required `--index PATH` (external SQLite database); `--repo PATH` (default `.`). Removes expired reports and prints the count. |
| `agents summarize REPORT` | `--format`. Produces bounded, cited offline synthesis from comparison JSON. |
| `migration plan REPORT` | `--synthesis PATH`, `--format`. Plans from comparison JSON and optional compatible synthesis. |
| `migration verify REPORT PLAN` | `--observed PATH`, `--format`. Checks JSON inputs, optional fresh post-change comparison, and matching archived sign-offs where available. Read the result even when the command exits 0. |
| `gates list REPORT_ID` | Emits gate state and append-only audit history as JSON. |
| `gates signoff REPORT_ID GATE_ID` | Required `--reviewer NAME`, `--decision approved\|rejected`, `--rationale TEXT`; optional `--ticket REF`. Requires a current committed revision pair and a signable gate pointer. |
| `export REPORT_ID_OR_JSON` | Required `--format markdown\|html` and `--output PATH`. Write a new file outside the scanned checkout. |
| `ci gate REPORT_ID_OR_JSON` | `--fail-on-confirmed` / `--no-fail-on-confirmed` (default on), `--fail-on-inferred` / `--no-fail-on-inferred` (off), `--fail-on-unapproved-gates` / `--no-fail-on-unapproved-gates` (on), `--allow-partial-coverage` / `--no-allow-partial-coverage` (off), `--expected-head SHA`, `--sarif-output PATH`. Prints a JSON verdict. |
| `ci sarif REPORT_ID_OR_JSON` | Required `--output PATH`. Writes SARIF 2.1.0 to a new file. |
| `serve`, `ui` | `--port N` (1–65535), defaults 8000 and 8501 respectively. Streamlit needs the dashboard extra. |

```powershell
$index = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\clearledger.sqlite'
New-Item -ItemType Directory -Force (Split-Path $index) | Out-Null
& $ia history compare feature/remove-legacy-risk-code --repo $repo --base main --index $index --format json
& $ia history compare --working-tree --base HEAD --repo $repo --format json
& $ia refs $repo --format json
& $ia callers fetch_merchant_exposure --repo $repo --ref main --format json
```

`refs` reads local Git metadata. It returns up to 200 names per category,
with `local_branches_truncated`, `remote_branches_truncated`, and
`tags_truncated` indicating omitted entries. Local priority is `main`,
`master`, then the checked-out branch, followed by other branch names in
refname order. The suggested base follows that priority and falls back to
`HEAD`. `current_branch` is null for a detached HEAD and `head_sha` is
null in an unborn checkout. Remote-tracking refs reflect the local checkout.

Set `IMPACTANALYSER_REPORT_DB` to the external SQLite file to look up an explicitly indexed report with `gates`, `export`, or `ci`. Without `--index`, the history CLI emits the comparison without persisting it. The API and dashboard persist comparisons in the configured store, which defaults to `~/.impactanalyser/reports`.

| Exit | Interpretation |
|---|---|
| `0` | Command succeeded. An inventory can contain individual failures. A comparison can contain confirmed findings. Verification can produce `manual_review` or `pending`. The CI gate uses 0 for a policy pass. |
| `1` | Application error for ordinary commands, `failed` from migration verification, or policy blocked from `ci gate`. |
| `2` | Invalid CLI usage. The CI commands also use 2 for invalid reports or failed artifact writes. |
| Other | Launchers relay the child exit code and return 130 if interrupted in the parent. |

### FastAPI reference

Use the exact prefixes below. Report IDs must be canonical UUID strings.

| Method and path | Parameters and successful response |
|---|---|
| `GET /v1/health` | None. Version, API version, report schema version and status. |
| `POST /v1/compare` | Required JSON `repo_path`; `base` defaults to `main`. Omitted/null `head` uses `HEAD` in committed mode. `working_tree`, `include_synthesis`, `include_plan`, `include_verification` default false; verification also requests a plan. Omit or null `head` for a preview. Optional `languages` array has at most 64 supported keys. Returns **201** with persisted report and enrichment. |
| `POST /api/v1/repos/profile` | JSON `repo_path`, optional `ref` (default `HEAD`). Returns the resolved commit and supported/unsupported families with counts and layers, plus skips. |
| `POST /api/v1/repos/refs` | JSON `repo_path` (1–4096 characters). Returns branch, HEAD, suggested base, arrays of names, three truncation flags, and flags for omitted non-UTF-8 names and a non-UTF-8 current branch. Applies the configured repository scope. Invalid, non-Git and out-of-scope paths return 400. Invalid body fields return 422. |
| `POST /v1/callers` | JSON `repo_path`, `symbol`, optional `ref` (default `HEAD`). Returns direct calls and transitive caller paths with certainty and evidence. |
| `POST /v1/source-search` | JSON `repo_path`, `query` (1–512 characters), `mode` (`callable`, `identifier`, `text` or `regex`), optional `ref` (default `HEAD`). Returns the resolved commit, matches, and result and scan limit indicators. Invalid queries and regex timeouts return 400. |
| `GET /v1/reports` | `limit` 1–100 (default 50). Returns unexpired report summaries. |
| `GET /reports/{report_id}` | Original stored comparison JSON, without the detail envelope. |
| `GET /v1/reports/{report_id}` | Comparison, grouped gates, and optional synthesis, plan and verification. |
| `GET /v1/reports/{report_id}/blast-radius` | Stored graph nodes, edges and paths. Older reports can return JSON `null`. |
| `GET /v1/reports/{report_id}/gates` | Returns `in_scope` and `baseline` arrays. |
| `GET /api/v1/reports/{report_id}/signoffs` | Current or stale ledger, gate statuses and audit history. |
| `POST /api/v1/reports/{report_id}/signoffs` | JSON `gate_id` (`/findings/N` or `/diagnostics/N`), `reviewer` (1–128), `decision` (`approved` or `rejected`), `rationale` (1–4000), optional `ticket_ref` (1–200). Returns the ledger with **201**. |
| `GET /api/v1/reports/{report_id}/evidence-diff` | Required query `path` (1–4096 characters, repository-relative evidence location); `line` 1–10,000,000 (default 1); `radius` 0–20 (default 5). Returns bounded base and head context, diff and truncation state. |
| `GET /api/v1/reports/{report_id}/export` | Required query `format=markdown` or `format=html`. Returns an attachment in the corresponding format. |
| `GET /docs`, `GET /redoc`, `GET /openapi.json`, `GET /docs/oauth2-redirect` | Interactive docs, alternate docs, schema and Swagger redirect helper. These framework routes also accept HEAD. |

POST schemas forbid extra fields and use strict types. Repository paths take 1–4096 characters; refs and caller symbols take 1–512. Successful application routes return **200** unless stated otherwise. **400** covers invalid comparisons, unsafe paths, invalid refs, failed caller resolution or a disallowed sign-off. The host guard can also return 400. **404** indicates a missing or expired report or an unregistered route. **422** indicates invalid schema, query input or report ID. **503** indicates an unavailable report store.

```powershell
$body = @{
    repo_path = 'D:\Build_with_codex\ClearLedger'
    base = 'main'
    head = 'feature/remove-legacy-risk-code'
    include_synthesis = $true
    include_verification = $true
} | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/v1/compare' -ContentType 'application/json' -Body $body
Invoke-RestMethod "http://127.0.0.1:8000/v1/reports/$($result.report.report_id)/blast-radius"
```

## 4. Streamlit dashboard

The page starts with **ImpactAnalyser** and **Read-only revision comparison**. Choose a **Workflow** in the sidebar. “Run a comparison or load a stored report to inspect its impact.” appears until a comparison is available. In the labels below, placeholders such as `{count}` stand for values rendered by the dashboard.

### Sidebar and workflow

| Order | Exact label | What it does |
|---|---|---|
| 1 | **Workflow** → **New comparison** | Opens **Compare revisions**. |
| 2 | **Local repository path** | Enter the local checkout directory inside the configured repository scope. Default `.`. Put a Windows path here. |
| 3 | **Refresh branches and languages** | Discovery runs after the repository path is entered or changed. Refresh after creating, deleting, or moving a ref. Invalid paths show “Branch discovery unavailable.” and clear old selections and language results. |
| 4 | **Base branch or ref** | Searchable selector with Git's suggested base, preferring `main`, then `master`, then the current branch, then `HEAD`. Select **Custom ref or commit SHA** to open **Base custom ref or commit SHA**. Committed mode uses the merge base with the selected target. Preview mode uses the base directly. |
| 5 | **Preview uncommitted local changes (working tree)** | Off by default. When on, disables **Target branch or ref** and its custom field and shows “The preview analyzes all supported source families present on disk.” Save editor buffers first. If staged and unstaged versions differ, the on-disk version wins. |
| 6 | **Target branch or ref** | Searchable selector with `HEAD` as the default. Choose a branch or select **Custom ref or commit SHA** to enter an expression such as `HEAD~1` or a SHA in **Target custom ref or commit SHA**. Selecting a different target refreshes the language profile. A valid checkout with an invalid comparison ref shows “Language profile unavailable.” |
| 7 | **Unsupported families in target revision · {families}**, **Entries skipped while profiling · {count}** | Conditional captions. Counts describe detected files and skipped entries, respectively. When no supported entries were detected the UI says “No supported languages detected in the target revision.” |
| 8 | **Languages to analyze** | Appears when the profile has supported families. Options are `Family (count)`, all selected by default. Deselect to narrow the scan; excluded supported files can make coverage partial. Counts are for the target revision. |
| 9 | **Offline AI synthesis** | Checked by default. Requests cited offline summaries. |
| 10 | **Migration planning** | Checked by default. Requests rollout suggestions. |
| 11 | **Structural verification** | Checked by default. Requests report/plan checks and implicitly requests a plan. |
| 12 | **Run comparison** | Saves the result to SQLite and shows it. Progress text is “Comparing revisions…” or “Analyzing working tree…”. A failed submit clears the previous report. |

**Workflow → Load report** opens **Stored reports**. **Recent comparisons** lists base → target and creation time in UTC, with no selection initially. **Or enter report ID** overrides the selection when populated. The **Load report** form button fetches the existing report and its saved enrichment from the configured store, without rerunning the comparison. Choose a row or enter its canonical UUID. If nothing happens, check that you clicked the form button. “Choose a comparison or enter a valid report ID.” calls for selecting a row or correcting the UUID. “Report not found or expired.” calls for checking the UUID, store and retention. “Report store unavailable.” calls for checking the store location and access. If you see “No reports have been stored yet.”, run a comparison in the same store first.

The selectors display local branches first, then `HEAD`, then refs
labelled **Remote: {name}** and **Tag: {name}**. A branch named `HEAD` is
shown as **Local: HEAD**. If Git has ref names that cannot be displayed
as UTF-8, select **HEAD** or enter a commit SHA to use those commits.
Equal names across these
groups resolve separately. If the ref list is truncated, choose
**Custom ref or commit SHA** for an omitted ref. A typed selector or SHA
must resolve to a local commit before analysis.

**Workflow → Look up callers** opens its own form, outside the four comparison tabs. Set **Local repository path** (default `.`) and select **Branch or ref** (default `HEAD`). Click **Refresh branches** after branches or tags move. Select **Custom ref or commit SHA** to use **Caller custom ref or commit SHA**. **Search mode** controls how the query is interpreted.

| Mode | Query and action |
|---|---|
| **Exact callable** | Enter a name, canonical ID or occurrence ID in **Callable name or canonical ID** and click **Look up callers**. Try a qualified name for Oracle. Use the exact ID from the error when several definitions match, including the parameter descriptor for Java overloads. |
| **Callable wildcard** | Enter a pattern such as `archive_*` in **Search query** and click **Search committed source**. Pick a **Matching callable** and use **Show callers for selected match**. |
| **Python identifier** | Enter a Python name such as `status_code` in **Search query** and click **Search committed source**. Finds exact lexical tokens in Python files, including variable uses. String and comment text is excluded. |
| **Literal text** | Enter the exact, case-sensitive text in **Search query** and click **Search committed source**. |
| **Regular expression** | Enter a pattern such as `\bstatus_code\b` without slash delimiters. Click **Search committed source**. Matching is line by line and case-sensitive by default. Add `(?i)` for case-insensitive matching. Narrow the expression if it times out. |

**Search matches** lists results for the displayed commit. Text, identifier and regex modes show **File**, **Line**, and a bounded **Source** excerpt. Search uses committed files at the selected ref, returns up to 100 results, and indicates skipped files. Use regex for a name in a non-Python file, such as a SQL column reference.

**Static callers** shows the target's canonical ID and **Commit {sha} · {count} callers**. With direct calls, **Direct call sites · {count}** is collapsed initially. Each entry shows `target ← source · certainty`, then `Source · file:line · rule` and the available snippet. Inspect the cited line to confirm what is called and where. Without direct calls, the page reports that none were resolved. **Inspect a caller path** appears when callers exist. Options show caller ID, certainty and hop count. Read the selected path from the target outward; inspect the weakest hop before treating an indirect caller as affected.

### Report header, metrics and downloads

The warning **Working-tree preview. Release sign-off requires a committed comparison.** appears in preview mode. The heading is `{requested base} → {requested head}` or `{requested base} → Working tree`. The metadata line shows **Head** (committed SHA) or **Fingerprint** (preview digest), **Base** (effective base SHA), **Coverage**, and **Report** (UUID). Check those first when comparing runs. A preview fingerprint can become stale after edits. Make a fresh committed comparison before release sign-off or CI.

| Row | Exact metric | What it counts |
|---|---|---|
| 1 | **Confirmed impacts** | Findings classified confirmed. Start with the cited surviving consumer. |
| 1 | **Inferred impacts** | Findings classified inferred. Validate assumptions and behavioral effects before changing code. |
| 1 | **Safe additions** | Observed compatible additions recognized by the rules. Inspect their evidence; review diagnostics separately. |
| 2 | **Changed-scope unknowns** | In-scope gate rows with a diagnostic plus findings with unknown certainty. |
| 2 | **Baseline diagnostics** | Baseline gate rows backed by diagnostics. This is separate from changed-scope unknowns. |
| 2 | **Verification** | `Not requested` when no verification is available. Other values render as `passed`, `failed`, `manual review`, `pending` or `ready`. Inspect the checks. A preflight pass can leave operational checks pending. |

When present, **{count} findings are behavioral reviews.** counts the body-change and write-to-read categories whose keys start with `behavioral_`. Gate headings count gate rows and can include finding-linked or generic readiness gates; those totals can differ from diagnostic metrics.

Use **Download Markdown report** or **Download HTML report**. The filenames are `impact-{report_id}.md` and `impact-{report_id}.html`. These are bounded executive exports. See [section 5](#5-exported-artifacts-and-ci-decisions).

The comparison tabs appear in this order: **Blast radius & code**, **Manual-review gates**, **Grounded AI risk brief**, **Migration & verification**.

### Blast radius & code

**Blast radius** shows one changed target at the center. **Graph consumer layer** and **Graph consumer language** constrain the available **Graph target** choices. Layer labels are **All**, **API**, **Backend**, **Database**, and **ML / Notebooks**, shown as applicable; languages come from the active findings. Graph nodes show the symbol, file and certainty on hover. Edges show relationship and certainty. Upstream consumers occupy successive rings along the reverse path. The legend uses teal for confirmed, ochre for inferred, purple for unknown and blue-gray for changed target. Drag to pan and scroll to zoom. A legacy report can have findings without stored graph paths.

“No impacted consumers were found in the available evidence.” appears when the report has no impacted consumers. **Safe addition evidence** appears in this state only when additions exist and is collapsed by default. It contains each addition's revision, path and line/range, rule, optional adapter and certainty, and available snippet. Verify the added declaration and inspect the gate tab for unresolved questions.

**Impacted existing code** has independent **Consumer layer**, **Consumer language**, **Certainty**, **Application or file path**, **Target symbol**, and **Finding kind** controls. The path field matches a case-insensitive substring. The **Certainty** choices are **All**, **confirmed**, **inferred**, and **unknown**. Start with a changed target and confirmed findings, then relax filters to inspect related reviews. If no results match, clear the filters one by one.

| Exact finding-kind option | Internal key | Suggested action |
|---|---|---|
| **Schema or contract change** | `schema_change` | Inspect the structural change and the surviving reference. |
| **Callable dependency** | `call_graph` | Walk direct and transitive callers of the changed callable. |
| **Callable body review** | `behavioral_body_change` | Compare behavior in the body and test the callers. |
| **Data write to reader** | `behavioral_write_to_read` | Compare writer predicates with reader filters and data assumptions. |
| **Python signature compatibility** | `python_signature_break` | Check required arguments, keyword names and unpacking. |
| **TypeScript signature compatibility** | `typescript_signature_break` | Check the changed parameter list against the surviving call site. |
| **JavaScript signature compatibility** | `javascript_signature_break` | Inspect the observed argument shape and dynamic gaps. |
| **Java signature compatibility** | `java_signature_break` | Check parameter types and the exact overload. |
| **Training-serving skew** | `ml_training_serving_skew` | Compare training and serving spans and validate feature shape. |

| Table column | Meaning |
|---|---|
| **Finding** | Zero-based JSON pointer such as `/findings/3`, local to this report. |
| **Certainty** | Final classification after path and rule limits. |
| **Kind** | Human label for the rule category above. |
| **Consumer** | Static consumer symbol or source occurrence ID. |
| **File** | Consumer source path, potentially including a notebook cell suffix. |
| **Target** | Changed symbol whose dependency is being reviewed. |

**Inspect a finding** selects a consumer and pointer. Read the exact rule and **confidence** score. A removal rule can describe the old identity after a rename. Check the actual change evidence and the surviving head reference. Each **Evidence {index} · {citation}** block shows its zero-based position in the finding, revision, file and line or range, rule, optional adapter and certainty, and any snippet. **Evidence location** groups unique file and line pairs in sorted order. Use the citation to match evidence from the risk brief.

| Header | When and default | Contents and next action |
|---|---|---|
| **Writer evidence · {operation}** | Selected finding has writer evidence; expanded. | Writer ID, source revision/file/line/rule, optional adapter and certainty, and available snippet. Read the `INSERT`, `UPDATE`, `DELETE`, or `MERGE` evidence as captured, then compare with surviving readers. |
| **Source context and base-vs-head diff** | When a finding is selected; collapsed. | **Evidence location** selects a path and line from the finding, its hops or writer. Turn on **Load source context** to read up to five lines on either side within bounds. Each context shows revision, path, status and numbered lines if present. `available` means the side was read, `missing` means it is absent on that side, and `unavailable` means the context could not be read safely. In the unified diff, `-` marks removed lines and `+` added lines. For missing or unavailable context or no diff, use saved spans and confirm the refs. “The diff exceeded the display bounds. Use the source context for review.” indicates a truncated or windowed diff. A preview requires the working-tree fingerprint still to match. |
| **Hop {index} · {relationship} · {certainty}** | Under **Dependency hops** for each stored edge; first expanded, later hops collapsed. | Target ← source, then the edge's source spans (revision, file, line/range, rule, optional adapter/certainty/snippet). Expand sequentially to trace the path and inspect the weakest hop. If the section says “No hop paths were stored for this finding.”, use the finding evidence and rerun if needed. |

### Manual-review gates

**In-scope changed-target gates · {count}** appears first. The ledger can show count badges for `pending` (orange, no current decision), `approved` (green), `rejected` (red), and `stale` (gray, earlier decision no longer current). The badges count signable ledger entries. The gate table may also show rows that have no ledger-backed decision.

| Column | Meaning |
|---|---|
| **Citation** | Pointer to the report diagnostic or finding. Generic checks can leave it blank. |
| **Rule** | Diagnostic category. Blank for rows without a diagnostic. |
| **File**, **Line** | Location of the diagnostic when present. |
| **Reason** | Observed gap, ambiguity or requested human decision. |
| **Status** | Ledger status when available for the in-scope table. A blank entry provides no approval. |

For a current committed report with signable gates, select **Manual gate**, fill **Reviewer**, choose **Decision** (`approved` or `rejected`), give a **Rationale**, optionally enter **Ticket reference (optional)**, and choose **Record sign-off**. Record the checks performed or the reason for rejection. Decisions are attributed to the entered local identifier; restrict access to the service and store. A stale or preview report needs a fresh committed comparison, and generic review checks may need evidence or remediation outside the sign-off form.

| Header | When and default | Contents and next action |
|---|---|---|
| **Sign-off audit history** | When audit entries exist; collapsed. | Newest first. **Gate** is the citation, **Reviewer** the recorded identifier, **Decision** the outcome, **Rationale** the justification, **Ticket** the optional tracking reference, and **UTC** the recorded time. Check exact report/revision identity and the latest applicable decision. |
| **Repo-wide baseline diagnostics · {count}** | Always on this tab; collapsed. | **Filter baseline by rule, path, or reason** reduces the baseline table without changing counts or review scope. Columns are **Citation**, **Rule**, **File**, **Line**, **Reason**. Separate persistent coverage backlog from questions about the proposed change. |

For `link.ambiguous`, check namespace/search-path evidence before asserting a dependency. For a dynamic Oracle statement or database link, ask the owner for representative runtime evidence. For unsupported migration syntax or PL/SQL grammar, inspect the original statements where indicated and validate in a controlled test system.

### Grounded AI risk brief

If synthesis was requested, the **Coverage {coverage} · {findings} findings and {diagnostics} diagnostics omitted by evidence budgets** caption gives coverage and counts excluded from synthesis. Consult the underlying report for omitted material. Each specialist expander starts **expanded** and appears when the corresponding specialist is present in the saved result.

| Exact header | What it suggests reviewing |
|---|---|
| **Schema Database Impact** | Changed database contracts and schema evidence. |
| **Application Api Consumers** | Surviving application or API consumers and their paths. |
| **Risk Evidence Synthesis** | Cross-layer risks, gaps and evidence requiring review. |

Each panel displays `[certainty] statement`, a finding/diagnostic pointer, and one or more evidence pointers. For example, `/findings/3/evidence/0` is a span in the fourth finding of the same report. If present, **Deterministic fallback · {reason}** explains why fallback was used. “No claims within this specialist’s evidence scope.” means the panel has no grounded claims to display. Follow citations and review certainty before using the text in a release decision.

**Inspect a citation** appears below the specialist panels when claims contain citations. It starts collapsed. Under **Report citation**, choose a finding to see its rule, certainty, target, consumer and numbered evidence. An evidence pointer opens the exact span. A diagnostic pointer opens its rule, certainty, reason and any saved location or excerpt. Check scope in **Manual-review gates** before treating a diagnostic as a sign-off requirement.

### Migration & verification

The heading is **Safe additive fast path**, **Phased rollout**, or **Manual planning review**. The caption counts **{count} consumers · {count} manual-review gates**. When no plan was requested the tab says so. The following expanders appear only for steps in the saved plan, each **expanded** by default. The additive plan contains **Expand** and **Validate**; a phased plan can contain all six.

| Exact header | Action inside and suggested next step |
|---|---|
| **Expand** | Introduce a compatible replacement alongside the current contract. Check old consumers before changing routing. |
| **Backfill** | Populate or reconcile the new representation. Establish restartability and data reconciliation tolerances. |
| **Validate** | Check schema and consumer contracts, including model/serving checks when relevant. Hold progression if validation fails. |
| **Switch** | Move consumers to the new contract in a controlled window. Keep a route back to the prior contract. |
| **Observe** | Watch agreed health, lag, divergence and reconciliation signals. Compare them with the rollback criteria. |
| **Contract** | Retire legacy behavior only after readiness, compatibility and recovery checks. Confirm there are no surviving legacy consumers. |

Every phase shows the saved **action** text, **Rollback trigger — {condition}**, and the list of checks. Execute or adapt suggested checks separately in your release process. The dashboard only displays them.

**Verification checks** appears below the steps. With verification enabled, **Result** is `passed`, `failed`, `manual`, or `pending`; **Check** is the machine-readable check name; **Evidence** is the supporting pointer if available; **Detail** explains the result or next evidence to supply. `preflight.plan_contract` checks structure and report identity. Revision, analysis-scope, confirmed-impact and manual-gate checks can restrict readiness. `post_step.source_contract` and `post_step.consumer_readiness` can ask for a new comparison or controlled evidence. Pending post-step work can coexist with a successful preflight.

Run operational tests through your release process and provide fresh evidence for post-step checks. Dashboard preflight evaluates the report, plan and review evidence.

### Screenshot index

These are earlier Wave 4 captures, with their original observations. Later Wave A/B/C versions add family selectors and ML/polyglot findings, working-tree mode, audit and sign-off controls, evidence diffs, and downloads. The current labels and expander defaults above take precedence over the figures.

| Capture | What to look for |
|---|---|
| [01 · Sidebar and breaking summary](../assets/ui-guide/01-sidebar-and-breaking-summary.png) | Compare inputs and report-level counts. |
| [02 · Blast-radius graph](../assets/ui-guide/02-blast-radius-graph.png) | Cross-application consumer nodes and certainty legend. |
| [03 · Impacted code inspector](../assets/ui-guide/03-impacted-code-inspector.png) | Evidence and a dependency hop for a selected finding. |
| [04 · Ambiguities and gates](../assets/ui-guide/04-ambiguities-and-manual-gates.png) | Scoped gate table above filtered baseline. |
| [05 · Grounded AI risk brief](../assets/ui-guide/05-ai-risk-brief.png) | Claims with certainty and cited pointers. |
| [06 · Migration and verification](../assets/ui-guide/06-migration-plan-and-verification.png) | Phases, rollback triggers and verification. |
| [07 · Safe additive fast path](../assets/ui-guide/07-safe-additive-fast-path.png) | One compatible addition and two phases. |
| [08 · No-change control](../assets/ui-guide/08-no-change-and-error-handling.png) | Zero change findings with baseline diagnostics visible. |

## 5. Exported artifacts and CI decisions

**HTML and Markdown.** The offline HTML report is a self-contained executive view. Markdown presents the same brief in a form suitable for a pull request. Start with the head or working-tree fingerprint, base SHA, coverage, verification, migration strategy, and report ID. **Confirmed**, **Inferred** and **Unknown findings** count findings by certainty. **Safe additions** counts recognized additions. **In-scope gates** and **Baseline diagnostics** count the grouped gate rows in the export. **Top impacted consumers** shows certainty and kind, target, consumer, bounded spans and hops. **In-scope manual gates** shows citation, status and reason. **Sign-off audit** shows gate, reviewer, decision, rationale, ticket and UTC. **Grounded AI risk brief** lists each specialist, certainty, claim, citations and fallback. **Migration phases** lists phase, action, rollback trigger and checks. The export can generate offline synthesis and a plan when omitted in the original detail. It limits findings, gate rows and audit entries to 40 each. Use the stored report for the complete evidence and check excerpts and rationale before sharing.

**SARIF 2.1.0.** In `runs[].results[]`, read `ruleId`, `level`, `message.text`, `locations`, and `properties`. Findings map confirmed to `error`, inferred to `warning`, and unknown to `note`. Diagnostics are notes. The classification remains in `properties.certainty`. Find report-local references in `findingId` or `diagnosticId`. File locations are repository-relative and findings anchor to head evidence. Notebook locations keep cell and within-cell line as `notebookCell` and `cellLine` properties. Use source evidence and the current CI policy together; a SARIF level alone does not determine the verdict. [OASIS SARIF 2.1.0 specification](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html)

**CI policy JSON.** Read `passed`, `blockers`, `counts`, `unapproved_gates`, `policy`, and the report/repository/base/head identities. Default policy blocks confirmed findings, partial coverage and unapproved in-scope signable gates. Inferred findings can optionally block. Current rejections, preview mode, a mismatched expected SHA, and a stale available ledger are independent blockers. A standalone comparison JSON file supplies evidence; approvals require the matching configured archive and a current revision pair. A policy block can still emit SARIF if you provided `--sarif-output`. Treat exit 1 as a policy rejection and exit 2 as an invocation or output failure.

```powershell
$comparisonJson = Join-Path $env:TEMP 'impact-comparison.json'
& $ia history compare feature/remove-legacy-risk-code --repo $repo --base main --format json |
    Set-Content -Encoding utf8 $comparisonJson
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$sarif = Join-Path $env:TEMP ('impact-' + [guid]::NewGuid() + '.sarif')
& $ia ci gate $comparisonJson --sarif-output $sarif
$gateExit = $LASTEXITCODE
```

## 6. Verified ClearLedger comparisons

These counts come from the read-only Wave 5 run on the release checkpoint, archived in [the development log](../development-log.md#2026-12-11--stage-8-closure-and-wave-5-local-release-hardening). Compare the same effective revisions and analysis scope to reproduce counts. Older Wave 4 screenshots were taken before later rules and can show different totals.

| Base → target | Confirmed | Inferred | Safe additions | What to inspect |
|---|---:|---:|---:|---|
| `main` → `feature/remove-legacy-risk-code` | 19 | 4 | 0 | PostgreSQL and Oracle risk-code or settlement-related paths. Trace a surviving reader and follow the suggested phased plan. |
| `main` → `feature/add-invoice-metadata` | 0 | 0 | 1 | Open the addition evidence and check the two-phase additive plan. |
| `main` → `feature/ambiguous-account-cleanup` | 2 | 1 | 0 | Inspect the unqualified `accounts` ambiguity separately from the two confirmed findings on other qualified paths. The ambiguous reference did not yield a confirmed link. |
| `main` → `feature/oracle-dynamic-settlement` | 0 | 13 | 0 | Read the inferred paths and manual gates for `EXECUTE IMMEDIATE`, `DBMS_SQL`, `@TREASURY_LINK` and `@ARCHIVE_DB`. |
| `ml-main` → `feature/ml-drop-risk-tier` | 14 | 11 | 0 | Trace the column through feature, model, training and serving consumers. Inspect notebook cell evidence where applicable. |
| `ml-main` → `feature/ml-training-serving-skew` | 0 | 1 | 0 | Read both training and serving spans and verify transform/feature compatibility. |
| `polyglot-main` → `feature/polyglot-drop-risk-tier` | 15 | 20 | 0 | Explore the 35-finding cascade across PostgreSQL, Python, Java/Spring, OpenAPI, TypeScript and ML. |
| `polyglot-main` → `feature/polyglot-java-ts-and-sql-break` | 1 | 2 | 0 | Inspect the Java call/signature evidence and the MySQL and T-SQL reader paths separately. |
| `main` → `main` | 0 | 0 | 0 | Use this as a control. Baseline diagnostics can still be present. |

In the same run, caller lookup returned 4 for `fetch_merchant_exposure`, 5 for `CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT`, 1 for `assess`, and 2 for `fetchMerchantExposure`. The strict gate on the tested comparison blocked on partial coverage, confirmed findings, and unapproved gates, and still produced SARIF. Treat these counts as evidence about those snapshots, rather than limits of the analyzer.
