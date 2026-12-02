# First Codex Task — Deterministic Repository Inventory Vertical Slice

## Objective
Implement a useful, read-only repository inventory CLI. This slice establishes stable file-routing and output contracts for later Python, SQL, Oracle PL/SQL, and OpenAPI analyzers.

## Required CLI
`impactanalyser scan <repo-path> --format json|text`

## Inventory classifications
Classify at minimum:
- Python: `.py`
- OpenAPI: `.json`, `.yaml`, `.yml` (content/structure detection must distinguish OpenAPI from arbitrary JSON/YAML)
- SQL: `.sql`
- Oracle PL/SQL: `.pks`, `.pkb`, `.pls`
- Migration files/directories: Alembic (`alembic/versions`), Flyway (`db/migration`, `migrations`), and Liquibase changelog naming conventions

Parsing SQL and PL/SQL is not required in this slice; classification is required so downstream adapter routing remains stable.

Inventory also recognizes Flyway migration filenames under `flyway/` and Liquibase paths, changelog names and formatted-SQL headers. These are classification hints. They do not validate changelog structure or migration execution. Python uses static package and source-root conventions. Different subprojects can yield the same import-qualified ID, so inventory preserves each occurrence's repository-relative path for scoped linking.

## Determinism and filesystem safety
1. Sort all emitted repository-relative paths lexicographically using POSIX `/` separators.
2. Apply deterministic exclusions for `.git`, `.venv`, `venv`, `__pycache__`, `node_modules`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `dist`, and `build`; support explicit user exclusions.
3. Do not follow directory symlinks. Detect and report symlinked files rather than traversing them. Avoid symlink loops.
4. Decode text as UTF-8 strictly. On decode failure, record a structured parse/read failure; do not crash or silently drop the file.
5. Enforce a configurable maximum file size and report skipped files with reasons.
6. Never execute scanned code, import scanned modules, or evaluate project configuration.

## Output contract
1. Validate JSON output through the Pydantic v2 `InventoryReport` model.
2. Include `schema_version` (initially `1.0`).
3. Include sorted files, `parse_failures`, and `skipped_files`.
4. A Python `SyntaxError` or invalid OpenAPI YAML is a per-file parse failure; continue scanning and exit successfully if the repository root itself was readable.
5. Reserve non-zero CLI exit codes for invalid arguments, missing roots, non-directory roots, or an unreadable repository root.
6. Keep scan errors distinct from CLI invocation errors.

## Extraction
- Extract Python class, function, and async-function definitions using `ast` without importing or executing source.
- Record repository-relative POSIX path and source line.
- OpenAPI classification may validate basic YAML/JSON syntax but must not claim full OpenAPI semantic validation in this slice.

## Tests
Cover nested paths, excluded directories, deterministic ordering, symlink handling, non-UTF-8 files, oversized files, Python syntax errors, invalid YAML, missing/unreadable roots, migration classification, and stable schema-versioned JSON output.

## Constraints
- Deterministic and offline.
- No LLM/API dependency or database connections.
- No SQL execution, migration execution, or source edits.
- Small modules; no monolithic scanner.

## Acceptance criteria
- Fresh installation runs against included fixtures.
- Repeated scans produce byte-stable JSON for unchanged inputs (excluding any intentionally variable absolute root field; prefer a normalized repository label instead).
- Every extracted symbol has a POSIX repository-relative path and source line.
- All parser/read failures and skipped files are visible.
- Tests and Ruff pass.
