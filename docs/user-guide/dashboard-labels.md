# Dashboard labels and suggested actions

Use this quick reference beside the [visual walkthrough](walkthrough.md).
The [complete manual](complete-manual.md#4-streamlit-dashboard) includes
every current control and expander. The
[output manual](outputs.md) covers the corresponding JSON fields.

## Sidebar inputs

| Label | What it tells you or controls | What to do |
|---|---|---|
| **Workflow** | **New comparison** compares committed revisions or previews the working tree. **Load report** reads a saved SQLite report. **Look up callers** shows static call sites at a single committed ref. | Run again when a ref moves. Reload by ID to revisit a specific comparison. For a callable before or after a change, select that revision in caller lookup. |
| **Local repository path** | Git checkout to analyse, under the configured allowed root. | Enter `D:\Build_with_codex\ClearLedger` to reproduce the examples. |
| **Refresh branches and languages** | Reloads saved Git refs and the selected committed target's language profile. | Refresh after a branch or tag changes. Invalid repositories clear the branch and language lists. |
| **Base branch or ref** | Searchable baseline selector. Defaults to the suggested base. Committed mode uses its common merge base with the target. Preview mode uses this ref directly. | Select `main` or use **Custom ref or commit SHA**, then enter a value in **Base custom ref or commit SHA**. |
| **Preview uncommitted local changes (working tree)** | Reads saved files on disk and disables the target-ref field. | Save your editor changes first. Use a committed comparison for release sign-off. |
| **Target branch or ref** | Searchable head selector, default `HEAD`. Changing it updates the language profile. Working-tree preview disables it. | Select a branch, remote-tracking ref, or tag. Select **Custom ref or commit SHA** to enter **Target custom ref or commit SHA**. |
| **Offline AI synthesis** | Attaches the local grounded risk brief. | Enable it for a cited summary of the deterministic findings and diagnostics. |
| **Migration planning** | Attaches rollout steps and rollback triggers. | Enable it when deciding how to sequence a change. |
| **Structural verification** | Attaches validation of the report and plan contract and requests the plan. | Enable it to see passed, pending and manual checks. |
| **Languages to analyze** | Shows supported families found at the target revision, with file counts. | Keep the default selection for broad coverage. Deselect a family for a scoped run and review the resulting coverage diagnostics. |
| **Run comparison** | Reads the selected commits or working tree and stores the result. | Wait for the spinner to disappear and confirm the report heading and resolved SHAs or fingerprint. An invalid submission clears the previous result. |
| **Recent comparisons**, **Or enter report ID**, **Load report** | Select a saved comparison or supply its lowercase UUID. A typed ID takes precedence. | Use the ID to share a reference within the same local store. Compare again if the report has expired. |

## Summary banner

The heading identifies the requested base and target. **Head** and **Base**
identify the analysed commits, with **Base** showing the effective base.
A working-tree report shows **Fingerprint** in place of **Head**.
**Report** is the stored run ID. **Coverage** is `complete` or
`partial` relative to the implemented analysis. Partial coverage means
some constructs or dependencies could not be resolved. Open the gate
tables to see where and why.

| Label | What it counts | Suggested action |
|---|---|---|
| **Confirmed impacts** | Evidence-supported target-to-consumer findings. Multiple findings can involve one file. | Inspect the surviving head reference, then decide whether to preserve compatibility or update that consumer. |
| **Inferred impacts** | Findings with a weaker link or change inference. | Follow the hops until the inference appears. Confirm it with the owner, controlled metadata or a targeted test. |
| **Safe additions** | Changes with positive additive proof, such as a supported nullable-column addition. | Open the addition evidence and check whether any manual gates still need attention. |
| **Changed-scope unknowns** | In-scope diagnostic rows plus findings whose certainty is unknown. Scope includes changed paths and paths witnessed by impact evidence. | Start with the in-scope gates. Prioritize the ones that can affect the target or its consumers. |
| **Baseline diagnostics** | Out-of-scope diagnostic rows. Base and head may each contribute a row for the same underlying issue. | Filter by rule or path to recover relevant context. Keep unrelated gaps separate from the change decision. |
| **Verification** | Overall structural verification status, or **Not requested**. | For **manual review**, gather human evidence. For **pending**, supply the outstanding observation. For **failed**, fix the failing check. **passed** or **ready** applies to the checks evaluated and the recorded evidence. |

The guide screenshots capture an earlier build. **Unknown blind spots** was
a combined count. In the captured ClearLedger example, the banner separates the 395
diagnostic rows into 195 changed-scope unknowns and 200 baseline diagnostics.
The gate totals are 197 and 201 because they can also include finding-linked
and general review gates. An unchanged revision still has 390 baseline
diagnostic rows and zero changed-scope unknowns in that capture. Current
totals depend on the selected revisions and available adapter rules.
**{count} findings are behavioral reviews.** counts callable-body and write-to-read
findings within the reported totals. Inspect these for possible side effects.

## Blast radius & code

- **Graph consumer layer** and **Graph consumer language** narrow the choices
  in **Graph target**. **Graph target** selects one changed symbol. The center is the
  target and the outer nodes are witnessed consumers. Colors show certainty.
  Hover for symbol, file and certainty or for the edge relationship.
  Pan and zoom for crowded labels. Change Graph target to switch between
  the PostgreSQL risk-tier and Oracle settlement-status dependencies.
- **Consumer layer**, **Consumer language**, **Certainty**, **Application or file path**,
  **Target symbol**, and **Finding kind** filter
  the table independently of the graph. Start with **confirmed** and a path
  substring such as `partner-gateway`, then inspect inferred rows.
- **Finding** is a report-local pointer to the finding. **Consumer** is the
  affected symbol, **File** is its source path, and **Target** is the changed
  symbol. **Inspect a finding** opens the selected row's evidence.
- **Kind** distinguishes structural changes, removed callable dependencies,
  callable body reviews, writes that can affect readers, signature
  compatibility and training-serving skew. See the [finding kinds](complete-manual.md#blast-radius--code) for how to
  act on each one.
- **Evidence {index} · {citation}** preserves the order in the report.
  **Evidence location** shows unique locations sorted by file and line.
  Evidence shows `base` or `head`, file, line or line range, rule, adapter,
  certainty, and a snippet when available. Read both sides to distinguish
  the original declaration from the surviving consumer or changed
  declaration. **Confidence** is the analyser's score for that finding.
- **Hop {index} · {relationship} · {certainty}** expands the exact edge evidence.
  Read `target ← consumer` as the consumer depending on the target. Each hop
  may have its own base and head spans. Inspect the weakest hop before
  acting on a multi-hop finding.
- **Safe addition evidence**, shown when there are additions and no impacted
  consumers, expands to the source rule and head span supporting each
  addition. Use it to confirm what was added and where.
- **Writer evidence · UPDATE** (or another DML verb) expands the writer's ID,
  head file and line, and exact source snippet. Follow **Dependency hops**
  to see the surviving reader and callers. Check the write's predicates and
  reader's filters before concluding what data a user will see.

## Caller lookup

Use a TypeScript, JavaScript, or Java callable name or a canonical ID in
the caller workflow. If a Java name is overloaded, choose a fully
qualified ID with the parameter types shown in the lookup message.

Choose **Look up callers** and provide the same local repository path as for
a comparison. **Branch or ref** selects one committed revision. Use
**Refresh branches** after refs change, or choose **Custom ref or commit SHA**
to open **Caller custom ref or commit SHA**. Enter a
simple name such as `fetch_merchant_exposure`, a qualified Oracle name such
as `CORE_LEDGER.PKG_AUDIT_LOGGER.LOG_EVENT`, or a canonical or occurrence ID.
Enter it in **Callable name or canonical ID** and click **Look up callers**.
Resolve an ambiguity with an exact ID.

The **Search mode** selector also offers **Callable wildcard**, **Python
identifier**, **Literal text**, and **Regular expression**. Use **Search
query** and **Search committed source** in these modes. Python identifier
search finds exact tokens, including variable references. See the
[manual](complete-manual.md#sidebar-and-workflow) for examples and limits.

**Static callers** shows the selected symbol and commit. **Direct call sites · {count}**
expands each immediate caller with the original file, line, rule and
snippet. **Inspect a caller path** selects one direct or transitive caller
and shows its strongest witnessed chain, starting at the target. An inferred
hop can reflect a typed or locally instantiated Python receiver. Empty
results indicate that this analysis resolved no static callers at that ref.

## Manual-review gates

**In-scope changed-target gates · {count}** appears first. Expand
**Repo-wide baseline diagnostics · {count}** to see the second table.
**Filter baseline by rule, path, or reason** searches rule, path, and
reason without changing the report or counts. In either table, scroll
horizontally to see **Line** and **Reason** when **File** takes most of the
width.

| Column | How to read it |
|---|---|
| **Citation** | `/diagnostics/7` identifies the eighth diagnostic in this report. `/findings/N` refers to a finding. A general gate can lack a citation. |
| **Rule** | Machine-readable reason category. A finding-linked or general gate can lack a diagnostic rule. |
| **File**, **Line** | Where the diagnostic was observed. A blank location means no exact source line was captured for that gate. |
| **Reason** | Why the analyser left a question open, or what it asks a reviewer to establish. |
| **Status** | Current ledger state where available for an in-scope gate. |

| Rule from the dashboard | What it means | What to check |
|---|---|---|
| `oracle.partial_grammar` | The Oracle adapter left part of the PL/SQL outside its supported grammar. | Read the named package or procedure around the reported line. Check whether the unparsed body uses the changed symbol. |
| `migration.sql_unsupported` | A SQL statement could not be interpreted as a supported migration operation. | Read the actual statement and confirm its effect in a disposable schema or controlled test. |
| `migration.alembic_unsupported` | The static scanner could not model an Alembic operation. | Inspect the named revision and its forward upgrade path. Establish the schema effect before making rollout decisions. |
| `link.ambiguous` | Several possible targets match a reference. | Check which schema and search path the consumer uses. Qualify the reference if appropriate and compare again. |
| `link.unresolved` | The source reference could not be linked to a known declaration. | Confirm the namespace or add the missing source evidence. |
| `oracle.dynamic_sql` or `oracle.database_link` | Runtime SQL or a remote object needs evidence beyond local static source. | Identify representative statements or remote objects with the owner and attach controlled evidence to the review. |

## Grounded AI risk brief

Each expandable specialist section contains claims in its evidence scope.
Use **Schema Database Impact**, **Application Api Consumers**, and
**Risk Evidence Synthesis** for the changed contract, consumer behavior,
and cross-layer evidence or gaps. Each claim gives its
certainty and pointers to its finding or diagnostic and supporting evidence.
A pointer such as `/findings/3/evidence/0` addresses one source observation
in that exact report. The omitted counts indicate evidence-budget limits.
**Deterministic fallback** means the result used the local fallback and
displays why. Use the brief to prioritize what to read. Verify the cited
evidence before relying on a claim in a release decision.

Expand **Inspect a citation** and choose a **Report citation** to inspect
the finding, exact numbered evidence span, or diagnostic behind a claim.

## Migration & verification

**Safe additive fast path** opens Expand and Validate. **Phased rollout**
opens the six phases below. **Manual planning review** asks for more
evidence before a rollout strategy can be chosen. The numbers under the
heading count plan consumers and manual gates.

| Expandable phase | What the section suggests |
|---|---|
| **Expand** | Introduce the compatible replacement alongside the current contract. Stop if the change locks, fails or breaks existing reads. |
| **Backfill** | Populate or reconcile the new representation in restartable batches. Pause if data reconciliation or lag exceeds limits. |
| **Validate** | Check the schema assertions and test affected consumers against the new contract. Keep using the old contract if validation fails. |
| **Switch** | Route consumers incrementally and retain a recovery path. Restore prior routing if errors, divergence or lag increase. |
| **Observe** | Compare health and reconciliation measures during the compatibility window. Roll back routing if agreed thresholds regress. |
| **Contract** | Retire the old contract after compatibility, readiness and recovery checks. Stop if any legacy consumer still depends on it. |

Each expander contains the action, **Rollback trigger — {condition}**, and checks to
perform. The **Verification checks** table lists **Result**, **Check**,
**Evidence**, and **Detail**. `preflight.plan_contract` validates the plan
against the report. `preflight.manual_review` identifies a human decision
and can cite its gate. `post_step.source_contract` can require a fresh
comparison for the observed change. `post_step.consumer_readiness`, when
present, calls for operational evidence. A preflight pass does not approve
a deployment or execute any rollback.
