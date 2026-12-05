# Engineer workflows

[Guide index](README.md) · [Dashboard walkthrough](walkthrough.md)

## Drop a column or rename an Oracle column

Compare ClearLedger's `feature/remove-legacy-risk-code` with `main`.
The verified fixture returned 15 confirmed and two inferred impacts. Select
the PostgreSQL risk-tier column to find consumers from merchant-api and
partner-gateway. Switch the graph target to the Oracle settlement-status
column to inspect existing views, packages, and reporting SQL. Filter
by path to isolate your team's files. Check the actual declaration or
migration alongside the consumer evidence before planning an edit.

Use the six-phase plan to keep the old contract available during rollout.
Assign an owner to every surviving consumer, and agree on readiness
checks and rollback triggers before retirement.

## Add a nullable column

Compare `feature/add-invoice-metadata` with `main`. Expect zero impacts and
one safe addition in this fixture. Inspect the safe-addition evidence for
`billing.invoices.external_po_ref` and read the additive expand-and-validate
plan. Have the responsible engineer review lock behavior and remaining
manual gates before applying any migration.

## Rename a Python function

Use a separate disposable Git fixture or your own working branch. Commit
a Python definition and a caller in a base revision. In the target commit,
rename the definition and leave the old caller deliberately present.
Run `scan-python` on the files to inspect definition IDs. Compare committed
revisions and use `history query --symbol` with the old ID to inspect any
observed definition or dependency changes. Read the comparison diagnostics
and open the caller in your editor to verify the old name is still used.

Python source analysis covers supported static constructs. Rename handling
and runtime dispatch coverage vary by reference shape, and a Python
definition rename can produce no impact finding. Treat the test as a
manual cross-check and use the project's caller tests before merging.

## Hit an unqualified table ambiguity

Compare `feature/ambiguous-account-cleanup` with `main`. In the verified
fixture, qualified references to `billing.accounts.status_flag` contributed
confirmed findings. The unqualified `accounts` query stays ambiguous
because the repository includes more than one candidate. Use the manual
gates and baseline filter to locate the query. Verify the intended schema,
then qualify the query or collect controlled metadata before changing it.
The ambiguous query contributed zero confirmed findings.

## Encounter Oracle dynamic SQL

Compare `feature/oracle-dynamic-settlement` with `main`. Nine inferred
impacts in this fixture trace the fee schedule change to views, synonyms,
and anchored package references. The report retains manual gates for
`EXECUTE IMMEDIATE`, `DBMS_SQL`, `@TREASURY_LINK`, and `@ARCHIVE_DB`.
Review the cited snippets with the Oracle owner and record external or
runtime dependencies with independent evidence. Static verification can
pass preflight while these remain unresolved.

## Check the control

Compare `main` with itself. Expect zero changed-scope unknowns, impacts,
and graph edges. Compare the baseline diagnostics with those in the change
report to distinguish existing coverage limits from what your change touches.
