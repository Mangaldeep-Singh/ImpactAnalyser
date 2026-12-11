# ImpactAnalyser

**Know what your code change can break — before you deploy it.**

ImpactAnalyser traces the impact of database, API, and application changes using
deterministic source analysis, evidence-backed findings, and local tools for
migration planning and structural verification.

**Start with the [complete user manual](docs/user-guide/complete-manual.md)** for
Windows setup, the CLI and HTTP reference, and every dashboard control, result,
and expandable section. The [guide index](docs/user-guide/README.md) links to
shorter walkthroughs and ClearLedger screenshots.

## Local capabilities

- Python source analysis using `ast`
- SQL schema/change analysis using SQLGlot where supported
- OpenAPI contract comparison
- PostgreSQL and Oracle analysis adapters
- Cross-layer dependency graph with evidence and confidence
- Grounded offline risk synthesis, migration recommendations, and structural verification
- Working-tree previews, revision-bound manual approvals, offline reports, and CI/SARIF gates
- CLI, FastAPI service, and Streamlit dashboard

Oracle analysis covers supported PL/SQL declarations and references.
Unsupported constructs, dynamic SQL, and external database links can produce
explicit unknowns for manual review.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,dashboard]'
impactanalyser --help
pytest
```

## Windows PowerShell quickstart

From the ImpactAnalyser checkout, install the CLI and dashboard and set
the repository scope in the same terminal that launches the app. The
example limits access to ClearLedger and keeps reports outside it.

```powershell
Set-Location 'D:\Build_with_codex\ImpactAnalyser'
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install '.[dashboard]'
$ia = '.\.venv\Scripts\impactanalyser.exe'
$repo = 'D:\Build_with_codex\ClearLedger'
$env:IMPACTANALYSER_REPOSITORY_ROOT = $repo
$env:IMPACTANALYSER_STORE_DIR = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\reports'
$index = Join-Path $env:TEMP "impact-history-$PID.sqlite"
$json = Join-Path $env:TEMP "impact-comparison-$PID.json"
& $ia version-info
& $ia scan $repo --format json
& $ia profile $repo --ref polyglot-main --format json
& $ia callers fetchMerchantExposure --repo $repo --ref polyglot-main --format json
& $ia history compare feature/polyglot-drop-risk-tier --base polyglot-main --repo $repo --index $index --format json |
    Set-Content -Encoding utf8NoBOM $json
& $ia ci gate $json --sarif-output (Join-Path $env:TEMP "impact-$PID.sarif")
& $ia export $json --format html --output (Join-Path $env:TEMP "impact-$PID.html")
```

The example drop can return a CI policy block. In each PowerShell terminal,
set the same environment variables before running one of these commands.

```powershell
& .\.venv\Scripts\impactanalyser.exe serve --port 8000
& .\.venv\Scripts\impactanalyser.exe ui --port 8501
```

Open the [FastAPI reference](http://127.0.0.1:8000/docs) or the
[Streamlit dashboard](http://127.0.0.1:8501/).

## Safety boundary

Run `impactanalyser scan ./sample-project --format json` for a version 1.0 inventory.
Use repeated `--exclude NAME` options for exact names or relative paths and
`--max-bytes N` to override the 2,000,000-byte limit. Scan a stationary checkout.
Links and junctions are skipped. SQL and PL/SQL are classified by extension.
Migration labels reflect directory or filename conventions. JSON/YAML detection
checks a top-level OpenAPI version marker. Unknown file types receive metadata only.
Per-file failures are included in successful reports. Root errors exit 1 and
invalid invocations exit 2.

The first release is read-only. It analyzes checked-out repository files and supplied schema/API artifacts. It must not connect to production databases, execute migrations, or modify application code automatically.

## Project status

See the [roadmap](docs/roadmap.md) for stage gates, [architecture](docs/architecture.md)
for component maturity, [testing](docs/testing.md) for verification commands,
and [changelog](CHANGELOG.md) for unreleased changes. See
[maintenance](docs/maintenance.md) for compatibility, triage and release procedures.

## Architecture contracts

- Adapters emit canonical URI-like identifiers and unresolved symbolic references; a separate linker resolves cross-adapter symbols.
- Dependency edges carry explicit certainty (`confirmed`, `inferred`, `unknown`) and structured evidence (`file`, `line`, `snippet`, `rule_id`).
- Path certainty is conservative: the weakest edge determines the path classification.
- Inventory output is a versioned Pydantic v2 contract with deterministic POSIX-style paths.
- Oracle dynamic SQL, synonyms, views, database links, and `%TYPE`/`%ROWTYPE` are explicit analysis cases, not silent omissions.

See `docs/architecture_decisions.md` for canonical ID rules, linking policy, certainty propagation, inventory contracts, and Oracle coverage boundaries.
