# Preview, review, and gate a change

## Preview local changes

In the dashboard, select **New comparison**, enter the repository and base
ref, and turn on **Preview uncommitted local changes (working tree)**.
The target ref is disabled. Save your editor buffers and run the comparison
again after editing. The preview uses the files on disk, including staged
changes that are still present there, unstaged edits, deletions, and
supported untracked files that Git does not ignore. When a file has staged
and unstaged versions, the on-disk version is the one analyzed.

```powershell
impactanalyser history compare --working-tree --base HEAD --repo $repo --format json
```

The base ref is used directly in a preview. The report carries
`comparison_mode="working_tree"`, a null `head_sha`, and a
`working_tree_digest` over captured source inputs. The `preview_note`
identifies the restriction on release sign-off. The report distinguishes missing
and unavailable files. Oversized, unreadable, and non-UTF-8 inputs can make
coverage partial. Non-materialized sparse-checkout files also produce
partial coverage. The capture reads each file within size bounds. If files
change during a scan, rerun the preview once the edits are saved. Previews
cannot receive release sign-off or pass the CI merge gate.

For HTTP, send `working_tree: true` and omit `head` on `POST /v1/compare`.

## Review and record manual gates

Create a committed comparison and use its report ID in the following
commands. CLI comparisons can persist to an external SQLite file with
`history compare --index <file>`. For CLI sign-off commands, set
`IMPACTANALYSER_REPORT_DB` to that file, or use the same
`IMPACTANALYSER_STORE_DIR` as the dashboard or API.

```powershell
impactanalyser gates list $reportId
impactanalyser gates signoff $reportId '/diagnostics/0' --reviewer 'schema-owner' --decision approved --rationale 'Checked surviving readers' --ticket 'ENG-42'
```

Use the actual gate citation from the report. The dashboard's
**Manual-review gates** tab shows pending, approved, rejected, and stale
states and the audit history. The API uses
`GET /api/v1/reports/{report_id}/signoffs` and
`POST /api/v1/reports/{report_id}/signoffs`. The POST body contains
`gate_id`, `reviewer`, `decision`, `rationale`, and optional `ticket_ref`.

Each decision is appended with its UTC timestamp and bound to the exact
report, repository, merge base, and head. The latest decision takes effect.
Moving either compared ref to a different effective revision pair makes
the earlier decisions stale. A new comparison has its own ledger. Legacy
reports without recorded local checkout provenance require a fresh
comparison before sign-off. Reviewer identifiers are supplied by local
operators. Restrict access to the local service and its SQLite store.

With verification enabled, **ready** means the release preflight passed
for the current committed pair, no confirmed breaks remain, and all
in-scope gates have been approved. Rejections fail verification. Baseline
diagnostics remain visible. Global analysis gaps and explicitly filtered
coverage can still require review. Operational staging checks remain a
separate step.

## Inspect source and export a report

In **Impacted existing code**, select a finding, expand **Source context
and base-vs-head diff**, choose an **Evidence location**, and turn on
**Load source context**. The viewer reads bounded source lines from each
revision and shows a unified diff when one is available. For previews, it
checks that the working tree still matches the captured fingerprint.
The FastAPI equivalent is
`GET /api/v1/reports/{report_id}/evidence-diff?path=src/app.py&line=12&radius=5`.

Use **Download Markdown report** for a PR brief or **Download HTML report**
for a standalone report that opens offline. The reports include findings,
evidence locations, dependency hops, audit decisions, grounded synthesis,
and rollout phases. Review the content for private paths and audit rationale
before sharing it.

```powershell
impactanalyser export $reportId --format markdown --output $briefPath
impactanalyser export $comparisonJson --format html --output $htmlPath
```

`GET /api/v1/reports/{report_id}/export?format=markdown` also accepts
`format=html`. CLI export paths must be new files.

## Run the merge gate in CI

Generate the comparison from trusted analyzer code in a job with the PR
head and base history available. Write artifacts to the runner's temporary
directory. Substitute the actual base ref and PR head SHA from the CI event.

```powershell
impactanalyser history compare $headSha --base $baseRef --repo $repo --format json |
    Set-Content -Encoding utf8NoBOM $comparisonJson
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
impactanalyser ci gate $comparisonJson --expected-head $headSha --sarif-output $sarifPath
exit $LASTEXITCODE
```

The gate emits versioned JSON with the policy, revision pair, counters,
and blockers. Exit codes are `0` for pass, `1` for a policy block, and `2`
for invalid inputs or a failed artifact write. Defaults block confirmed
findings, unapproved changed-scope gates, and partial coverage. Options
include `--fail-on-inferred`, `--no-fail-on-confirmed`,
`--no-fail-on-unapproved-gates`, and `--allow-partial-coverage`.
Rejected current sign-offs block regardless of the pending-gate option.
An exported JSON report supplies evidence. The configured local archive
supplies approvals when it contains the same report and exact revision
pair. A fresh standalone CI report starts with pending gates.

Coverage describes supported static analysis. The repository profile lists
recognized file families without adapters. Use that profile alongside the
decision when a pull request changes an unsupported family.

The gate writes SARIF before returning a policy failure. To generate the
artifact separately, run
`impactanalyser ci sarif $comparisonJson --output $sarifPath`.
Finding certainty maps to error, warning, or note, with repository-relative
head evidence locations. Notebook locations preserve the cell and cell line
as properties. SARIF follows the [OASIS 2.1.0 specification](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html).
