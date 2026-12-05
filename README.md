# ImpactAnalyser

**Know what your code change can break — before you deploy it.**

ImpactAnalyser traces the impact of database, API, and application changes using
deterministic source analysis, evidence-backed findings, and local tools for
migration planning and structural verification.

**Start with the [user guide](docs/user-guide/README.md)** for Windows setup, the
CLI and HTTP reference, the dashboard walkthrough with real ClearLedger
screenshots, and the output interpretation manual.

## Local capabilities

- Python source analysis using `ast`
- SQL schema/change analysis using SQLGlot where supported
- OpenAPI contract comparison
- PostgreSQL and Oracle analysis adapters
- Cross-layer dependency graph with evidence and confidence
- Grounded offline risk synthesis, migration recommendations, and structural verification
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
and [changelog](CHANGELOG.md) for unreleased changes.

## Architecture contracts

- Adapters emit canonical URI-like identifiers and unresolved symbolic references; a separate linker resolves cross-adapter symbols.
- Dependency edges carry explicit certainty (`confirmed`, `inferred`, `unknown`) and structured evidence (`file`, `line`, `snippet`, `rule_id`).
- Path certainty is conservative: the weakest edge determines the path classification.
- Inventory output is a versioned Pydantic v2 contract with deterministic POSIX-style paths.
- Oracle dynamic SQL, synonyms, views, database links, and `%TYPE`/`%ROWTYPE` are explicit analysis cases, not silent omissions.

See `docs/architecture_decisions.md` for canonical ID rules, linking policy, certainty propagation, inventory contracts, and Oracle coverage boundaries.
