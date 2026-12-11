# Installation and feature reference

[Guide index](README.md)

## Setup and launch

Run the [Windows quickstart](README.md#windows-quickstart) to install the
CLI and dashboard. Run `python -m pip install -e '.[dev,dashboard]'` through
the virtual environment if you also want the development tools.

Use PowerShell 7 for these examples, including UTF-8 JSON written with
`Set-Content -Encoding utf8`. Set the same environment in each terminal. Use separate
terminals if you want both local services open.

```powershell
Set-Location 'D:\Build_with_codex\ImpactAnalyser'
$env:IMPACTANALYSER_REPOSITORY_ROOT = 'D:\Build_with_codex'
$env:IMPACTANALYSER_STORE_DIR = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\reports'
# FastAPI terminal
.\.venv\Scripts\impactanalyser.exe serve --port 8000
# Streamlit terminal, after setting the same environment
.\.venv\Scripts\impactanalyser.exe ui --port 8501
```

Use [OpenAPI docs](http://127.0.0.1:8000/docs),
[API health](http://127.0.0.1:8000/v1/health), and the
[dashboard](http://127.0.0.1:8501/). The launchers bind to loopback.
Press **Ctrl+C** in each terminal when finished.

## CLI command reference

Examples below assume the executable is installed in the virtual environment.
From the ImpactAnalyser checkout, set these reusable PowerShell variables.

```powershell
$ia = '.\.venv\Scripts\impactanalyser.exe'
$repo = 'D:\Build_with_codex\ClearLedger'
$index = Join-Path $env:LOCALAPPDATA 'ImpactAnalyser\clearledger.sqlite'
New-Item -ItemType Directory -Force (Split-Path $index) | Out-Null
```

| Command | Options and result |
|---|---|
| `& $ia version-info` | Prints the installed version. The root command and each command group expose `--help`. |
| `& $ia scan $repo --format json` | Inventories the current checkout. Default format is `text`. Repeat `--exclude NAME` for literal names or paths. Use `--max-bytes N` to bound each file read. |
| `& $ia scan-python (Join-Path $repo 'apps/merchant-api/src/merchant_api/db/queries.py')` | Prints one file's Python definitions as JSON. Use `--root PATH` to set the path and module context explicitly. |
| `& $ia oracle-coverage` | Prints the Oracle adapter's conservative coverage declaration and limitations. |
| `& $ia profile $repo --ref ml-main --format json` | Counts supported and recognized unsupported file families at a committed ref, grouped by layer. |
| `& $ia callers fetch_merchant_exposure --repo $repo --ref main --format json` | Lists direct call sites and transitive static callers. Accepts a Python name, qualified Oracle name, or exact ID. Defaults to `HEAD` and text. |
| `& $ia history compare feature/remove-legacy-risk-code --repo $repo --base main --format json --index $index` | Compares the unique merge base with the target tip. The target is positional. Base defaults to `main`. Include `--index` to save the report in SQLite. |
| `& $ia history commit HEAD --repo $repo --parents first --format json` | Lists parent-relative file changes. `--parents all` inspects every parent. Use `--blame PATH` for line attribution within that commit. |
| `& $ia history query --repo $repo --ref main --path 'apps/merchant-api/src/merchant_api/db/queries.py' --format json` | Lists reachable file changes and change frequency. `--path` matches a repository-relative path. `--since` is inclusive and `--until` exclusive. `--index` is optional. |
| `& $ia history query --repo $repo --symbol 'pg://billing/merchant_accounts/column/risk_tier_code' --format json` | Selects indexed source symbol history, including occurrences, observed dependency events, and change frequency. The same ref, time and path filters are available. |
| `& $ia agents summarize impact.json --format json` | Reads a comparison report and emits a bounded offline synthesis. |
| `& $ia migration plan impact.json --synthesis risk.json --format json` | Generates a plan from the report and optional compatible synthesis. |
| `& $ia migration verify impact.json plan.json --observed observed.json --format json` | Checks the plan against its original report and, optionally, a fresh comparison. Omit `--observed` to run structural preflight only. |
| `& $ia serve --port 8000` | Starts FastAPI. Default port is 8000. |
| `& $ia ui --port 8501` | Starts Streamlit. Default port is 8501. Requires the dashboard extra. |

History and planning commands default to text unless an example specifies
JSON. Use `Set-Content -Encoding utf8` to keep JSON readable by the next
command. Save and chain reports like this:

```powershell
& $ia history compare feature/remove-legacy-risk-code --repo $repo --base main --format json --index $index |
    Set-Content -Encoding utf8 impact.json
& $ia agents summarize impact.json --format json | Set-Content -Encoding utf8 risk.json
& $ia migration plan impact.json --synthesis risk.json --format json |
    Set-Content -Encoding utf8 plan.json
& $ia migration verify impact.json plan.json --format json
```

Use `--languages python,notebook` on `history compare` to narrow a run.
The profile output lists the accepted keys for the chosen repository and ref.
The API accepts the corresponding `languages` array on `POST /v1/compare`.
Omitting the filter analyzes all supported families. Excluded supported
files produce partial coverage and scope diagnostics.

Inspect `$LASTEXITCODE` immediately after the command when scripting. Check
the report's verification and coverage fields as well as the process result.
The [output manual](outputs.md#exit-codes-and-http-errors) explains each code.

## Polyglot analysis

The profile includes TypeScript, JavaScript, Java, MySQL, and T-SQL when
the selected commit contains detected files in those families. Pass the
returned keys to the optional `languages` comparison filter.
For example, `--languages java,typescript,openapi,postgresql` scopes a
comparison to Spring handlers, TypeScript clients, API contracts and
PostgreSQL. Keep all detected languages selected when you need the full
cross-layer path. Filtered comparisons can have partial coverage.

Examples of supported cross-layer paths include a TypeScript HTTP call through
an OpenAPI operation and Spring handler to a PostgreSQL column, and native
MySQL or T-SQL migration changes back to their reporting queries. Static
TypeORM mappings and literal Prisma raw SQL are supported. Prisma model
calls without a mapping, dynamic JDBC queries, JPQL and remote SQL Server
relations can require manual review.

The [workflow governance reference](workflow-governance.md) covers
`history compare --working-tree`, `gates list`, `gates signoff`,
`export`, `ci gate`, and `ci sarif`, plus the sign-off,
evidence-diff, and executive export HTTP routes.

## HTTP endpoint reference

Use the [OpenAPI docs](http://127.0.0.1:8000/docs) to explore request and
response contracts. All routes below are relative to
`http://127.0.0.1:8000`.

| Method and path | Result |
|---|---|
| `GET /v1/health` | Health status, app version, API version, and comparison schema version. |
| `POST /v1/compare` | Creates and stores a comparison. Returns HTTP 201 with the versioned detail envelope. |
| `POST /api/v1/repos/profile` | Accepts `repo_path` and optional `ref`. Returns the resolved commit, detected supported and unsupported families, and skipped file count. |
| `POST /v1/callers` | Accepts `repo_path`, `symbol`, and optional `ref` (default `HEAD`). Returns direct call sites and transitive caller paths with source evidence. |
| `GET /v1/reports?limit=50` | Lists active report summaries. The limit accepts 1 through 100. |
| `GET /reports/{report_id}` | Returns the original stored comparison JSON. Use this route for the same payload emitted by the history CLI. |
| `GET /v1/reports/{report_id}` | Returns the comparison, grouped gates, and optional synthesis, plan, and verification. |
| `GET /v1/reports/{report_id}/blast-radius` | Returns the stored graph. A legacy report may return JSON `null`. |
| `GET /v1/reports/{report_id}/gates` | Returns in-scope and baseline gate arrays. |
| `GET /docs`, `GET /redoc`, `GET /openapi.json` | Interactive reference, alternative reference, and OpenAPI schema. |
| `GET /docs/oauth2-redirect` | FastAPI's Swagger UI OAuth callback helper. |

```powershell
$request = @{
    repo_path = 'D:\Build_with_codex\ClearLedger'
    base = 'main'
    head = 'feature/remove-legacy-risk-code'
    include_synthesis = $true
    include_plan = $true
    include_verification = $true
} | ConvertTo-Json
$response = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/v1/compare' -ContentType 'application/json' -Body $request
$id = $response.report.report_id
Invoke-RestMethod "http://127.0.0.1:8000/v1/reports/$id/blast-radius"
```

`repo_path` is required. `base` defaults to `main`, `head` to `HEAD`,
and all three inclusion flags to false. Requesting verification also includes
the plan used by verification. Use canonical lowercase hyphenated UUIDs to
look up reports.

## SQLite report storage

- The CLI writes to the SQLite file named by `--index`. API and dashboard
  write to repository-scoped files in `IMPACTANALYSER_STORE_DIR`.
- Keep the store outside scanned checkouts. The service limits repository
  paths to `IMPACTANALYSER_REPOSITORY_ROOT`. With no settings, the root is
  the launch directory and the store is `.impactanalyser/reports` under
  the user's home directory.
- Set `IMPACTANALYSER_REPORT_DB` to a CLI SQLite file before starting the
  service to make that archive available for lookup. Database permissions
  and retention need local housekeeping.
- Comparisons are immutable and available for 30 days from report creation.
  Expired reports are excluded from listing and lookup. Expiry limits access
  through the application, while database files remain on disk.
- New service reports persist their enrichment with the original
  comparison. Older records can load without enrichment or stored graph paths.
