# ImpactAnalyser user guide

ImpactAnalyser compares committed Git revisions or previews a working tree and traces observed changes
to existing consumers. Inspect findings in the CLI, through the local API,
or in the dashboard. Use the reported source spans and dependency paths to
decide what to examine before deployment.

## Guide index

The [complete user manual](complete-manual.md) is the primary reference for
installation, features, CLI and HTTP contracts, dashboard controls, and
report interpretation.

| Guide | Use it to |
|---|---|
| [Installation and feature reference](reference.md) | Install and launch the local tools and find command examples. |
| [Dashboard walkthrough](walkthrough.md) | Compare refs, explore the graph and evidence, and reload a report. Includes eight real captures. |
| [Dashboard labels and suggested actions](dashboard-labels.md) | Decode each control, counter, table and expandable section, with what to check next. |
| [Output interpretation](outputs.md) | Read report fields, certainty, provenance, blind spots, claims, and verification results. |
| [Engineer workflows](scenarios.md) | Work through five common changes and a no-change control. |
| [Preview, sign-offs, exports, and CI](workflow-governance.md) | Review changes before committing, record decisions, and produce CI artifacts. |
| [High-impact enhancements](high-impact-enhancements.md) | Review a ranked assessment of product gaps and proposed investments. |

## Windows quickstart

Use Python 3.12 or newer and Git on PATH. Open PowerShell 7 and run the
following from the ImpactAnalyser checkout. The sample workspace has
ImpactAnalyser and ClearLedger as siblings.

```powershell
Set-Location 'D:\Build_with_codex\ImpactAnalyser'
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dashboard]'
.\.venv\Scripts\impactanalyser.exe version-info
.\.venv\Scripts\impactanalyser.exe scan 'D:\Build_with_codex\ClearLedger'
```

Point the service at your local workspace and store reports outside the
scanned checkouts.

```powershell
$env:IMPACTANALYSER_REPOSITORY_ROOT = 'D:\Build_with_codex'
$env:IMPACTANALYSER_STORE_DIR = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\reports'
.\.venv\Scripts\impactanalyser.exe ui --port 8501
```

Open [the dashboard](http://127.0.0.1:8501/). Select **New comparison**, set
the repository path to `D:\Build_with_codex\ClearLedger`, the base to
`main`, and the target to `feature/remove-legacy-risk-code`. Leave the
three analysis options checked and run the comparison. Read the impact
banner, select a graph target, and open a finding to inspect its evidence.
Use **Load report** to reopen a saved result. See the [walkthrough](walkthrough.md).

The product reads local artifacts and Git objects. Comparison does not
execute scanned code or migrations. Keep report files local and treat their
source snippets and paths as repository data.
