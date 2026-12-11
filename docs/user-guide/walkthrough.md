# Dashboard walkthrough

[Guide index](README.md) · [Output interpretation](outputs.md)

The captions below describe actual ClearLedger comparisons from the local
dashboard. Counts apply to the captured revisions and report configuration.
The [complete manual](complete-manual.md#4-streamlit-dashboard) documents
current controls added after these captures.

## 1. Run a comparison

Open [the dashboard](http://127.0.0.1:8501/). In the sidebar, choose
**New comparison**. Set the local repository path, **Base branch or ref**
and **Target branch or ref**. The path must name a Git checkout inside the
configured allowed root. Use local branches or revisions. The default base
is `main` and the default target is `HEAD`.

Enable **Offline AI synthesis** for cited claims, **Migration planning**
for a rollout proposal, and **Structural verification** for the checklist
and report contract results. Verification also requests the plan. Select
**Run comparison** and wait for the summary. The dashboard stores the
report, and shows its ID, resolved head and merge-base revisions, coverage,
five analysis counters, and verification status.

![ClearLedger sidebar, breaking-change summary and Oracle graph](../assets/ui-guide/01-sidebar-and-breaking-summary.png)

## 2. Explore the blast radius

On **Blast radius & code**, use **Graph target** to switch between the
PostgreSQL and Oracle impacts. A graph displays one changed symbol and its
witnessed consumers at a time. Hover over nodes and edges for context.
Drag to pan and scroll to zoom. Use the legend to read the certainty colors.
The table's filters are independent of **Graph target**.

The first capture shows the Oracle settlement-status graph. The next shows
the PostgreSQL risk-tier graph, including consumers from merchant-api and
partner-gateway.

![Cross-application PostgreSQL blast radius with certainty legend](../assets/ui-guide/02-blast-radius-graph.png)

## 3. Open an affected consumer

Filter the impacted code table using **Certainty**, **Application or file
path** and **Target symbol**. The application/path field matches a
case-insensitive substring. Choose **Inspect a finding** by its consumer and
pointer. Read the rule, confidence, revision, file and line, adapter, and
snippet. Under **Dependency hops**, expand **Hop {index} · {relationship} · {certainty}** to follow each witnessed
step. The arrow in an evidence row points from the consumer toward what it
depends on. Older reports may display findings with no stored hop paths.

![Filtered partner-gateway finding with source spans and dependency hop](../assets/ui-guide/03-impacted-code-inspector.png)

## 4. Triage uncertainties and gates

Open **Manual-review gates**. The first table contains gates attached to
changed or impacted paths, plus finding-linked gates. Expand
**Repo-wide baseline diagnostics · {count}** for out-of-scope coverage detail. Enter a term in
**Filter baseline by rule, path, or reason** to reduce the baseline table.
The banner counts diagnostic rows, while the tab counts manual-gate rows.
The latter can also contain finding or generic readiness gates.

In the account-cleanup comparison, search the baseline for `accounts` to
see the ambiguous, unqualified lookup. Use the citation, reason and source
location to distinguish it from the qualified account consumers.

![In-scope gates above the baseline table filtered for account ambiguity](../assets/ui-guide/04-ambiguities-and-manual-gates.png)

## 5. Read the grounded risk brief

Open **Grounded AI risk brief** and expand a specialist. Each claim comes
with its certainty, report-local finding or diagnostic ID, and evidence
IDs. Match `/findings/N` to the inspector and `/diagnostics/N` to the
underlying comparison report. Read omitted counts as evidence-budget limits.
If the tab shows a deterministic fallback badge, read the fallback reason.
The default dashboard uses offline synthesis.

![Grounded risk brief with role sections, certainty and citations](../assets/ui-guide/05-ai-risk-brief.png)

## 6. Inspect rollout steps and verification

Open **Migration & verification**. For a phased plan, read each action,
rollback trigger, and check for Expand, Backfill, Validate, Switch, Observe,
and Contract. The verification table shows check result, evidence pointer
when available, and detail. Structural preflight checks the report and plan
contract. Operational checks and sign-off remain a human responsibility.

![Six-phase rollout plan and its verification table](../assets/ui-guide/06-migration-plan-and-verification.png)

## 7. Confirm an additive result

Run `feature/add-invoice-metadata` against `main`. The live report has
zero impacts and one safe addition. Open **Safe addition evidence** under
**Blast radius & code**, then find the shorter expand-and-validate plan
under **Migration & verification**. Check that unresolved issues stay
visible through manual gates.

![Zero impacts and one safe addition with the additive migration plan](../assets/ui-guide/07-safe-additive-fast-path.png)

## 8. Reload and validate inputs

To reload a report, copy the ID shown in the summary. Select **Load report**
in the sidebar and choose **Recent comparisons**, or paste the ID into
**Or enter report ID**. Select **Load report**. A fresh session should show
the same ID, metrics, evidence and saved enrichment. A missing or expired
ID shows an error. A malformed ID, invalid repository, or unavailable ref
also shows an error. A failed submission clears the displayed report.
Load a saved report again to return to an earlier result.

For a no-change control, compare `main` with `main`. The live control has
zero impacts, additions, graph edges and changed-scope unknowns. Baseline
diagnostics remain visible because their coverage conditions still exist.
The capture is the no-change result. Invalid repository and ref behavior
were checked separately in the browser.

![No-change control with zero scope unknowns and retained baseline diagnostics](../assets/ui-guide/08-no-change-and-error-handling.png)

The screenshots were captured from rendered Streamlit pages with real local
comparisons. The temporary server was stopped afterward.
