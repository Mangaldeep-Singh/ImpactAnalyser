# ImpactAnalyser

**Know what your code change can break — before you deploy it.**

ImpactAnalyser is an evidence-backed engineering intelligence platform for analyzing the impact of database, API, and application changes. Its intended architecture combines deterministic static analysis with specialized agents for migration planning and verification.

## Intended product scope

- Python source analysis using `ast`
- SQL schema/change analysis using SQLGlot where supported
- OpenAPI contract comparison
- PostgreSQL and Oracle analysis adapters
- Cross-layer dependency graph with evidence and confidence
- Risk assessment, migration recommendations, and contract-test generation
- CLI and web dashboard

Planned Oracle PL/SQL extraction starts conservatively: package, procedure, function, cursor, and embedded-SQL reference extraction. Unsupported constructs must be reported, not silently treated as understood.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,dashboard]'
impactanalyser --help
pytest
```

## Safety boundary

The first release is read-only. It analyzes checked-out repository files and supplied schema/API artifacts. It must not connect to production databases, execute migrations, or modify application code automatically.

## Project status

The committed scaffold includes Python definition extraction, shared models, linker and graph primitives. The inspected working tree also contains repository inventory. See the [roadmap](docs/roadmap.md) for stage gates, [architecture](docs/architecture.md) for component maturity, [testing](docs/testing.md) for verification commands and [changelog](CHANGELOG.md) for unreleased changes.

## Architecture contracts

- Adapters emit canonical URI-like identifiers and unresolved symbolic references; a separate linker resolves cross-adapter symbols.
- Dependency edges carry explicit certainty (`confirmed`, `inferred`, `unknown`) and structured evidence (`file`, `line`, `snippet`, `rule_id`).
- Path certainty is conservative: the weakest edge determines the path classification.
- Inventory output is a versioned Pydantic v2 contract with deterministic POSIX-style paths.
- Oracle dynamic SQL, synonyms, views, database links, and `%TYPE`/`%ROWTYPE` are explicit analysis cases, not silent omissions.

See `docs/architecture_decisions.md` for canonical ID rules, linking policy, certainty propagation, inventory contracts, and Oracle coverage boundaries.
