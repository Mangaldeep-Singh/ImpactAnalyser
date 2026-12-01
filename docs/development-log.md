# Development log

## 2026-11-29 — Governance preparation / GOV-001

Established the stage gates, architectural capability inventory, feasibility assessment, testing strategy, decision register, templates and unreleased changelog. Consolidated project instructions and linked the documentation from the README.

Files: AGENTS.md, README.md, CHANGELOG.md, docs/{roadmap,architecture,feasibility-study,testing,development-log}.md, docs/adr/ and docs/templates/.

Verification scope: documentation links, roadmap dependencies, status vocabulary, Markdown structure and staged diff. Application tests and type checks are outside this documentation check. The inventory and skill-library changes were already present in the inspected checkout. No remote or CI workflow was configured.

Commit evidence: baseline d30289d and Git workflow 5122dc5. Locate this entry's introducing commit with `git log --diff-filter=A --format=%H -- docs/development-log.md`. Next step: obtain approval for the Stage 1 audit and confirm the intended GitHub repository.

Documentation check results: 16 Markdown files checked for balanced fences, 17 local links resolved, and all 20 roadmap rows passed ordering, predecessor and status checks. Mermaid rendering was not tested.

## 2026-11-30 — Stage 1 and inventory baseline audit

Configured the requested origin locally. GitHub advertised zero refs. Local master remains at d30289d; stable branch policy still needs reconciliation. Committed the skill library (751523d), independent lint cleanup (6c567ad) and inventory engine, CLI, schema, tests, packaging and usage (a0f7533).

Ran `.venv/Scripts/python.exe -m pytest -v -rs` after adding SQL, generic migration directory and Liquibase assertions: 9 passed, 1 skipped in 2.27s. Windows denied native symlink creation (1314). `.venv/Scripts/python.exe -m ruff check src tests` returned `All checks passed!`. Repository scan exited 0; missing root exited 1. Next checks: resolve stable branch policy and verify link traversal and clean installation on a capable runner.

## 2026-11-30 — Stage 1 closure and Stage 8 design

Renamed master to main, fast-forwarded d30289d to a8e104b, and pushed main. Remote HEAD and refs/heads/main both resolved to a8e104b748986ec78ff5eed15481c70fc155798c. Stage 1 is complete. Stage 8 design began on a local documentation branch; its runtime and Stage 7 acceptance remain pending.

Added the history design and proposed ADR-006; updated the ADR register, architecture, feasibility, testing and roadmap. Verification scope covers document links, Markdown and the staged change set. Application tests were not run for this documentation task. Locate this design commit with `git log --diff-filter=A -- docs/git-history-engine.md`. Next: review comparison semantics and index retention before implementation.

## 2026-11-30 — Stage 7 local acceptance and Stage 9 Python identity

Local main fast-forwarded to a2b8450. On the feature branch, 5e1b985 fixed inventory AST typing, scoped mypy import overrides to yaml and networkx, and added a Windows junction test. The non-administrator junction run passed. Built impactanalyser-0.1.0-py3-none-any.whl and installed it into a temporary clean venv. From outside the checkout its installed CLI scanned the repository tests (schema 1.0, five files, zero failures). Verified the import came from the venv and removed the temporary directory.

23b7efe consolidated both Python producers on one qualified-ID extractor. Four layout regression cases failed before the change and passed afterward, including nested async methods and three-line shifts. On Windows, `.venv/Scripts/python.exe -m pytest -v -rs` reported 14 passed, 1 skipped in 1.58s (native symlink creation denied, WinError 1314). `.venv/Scripts/ruff.exe check src tests` returned `All checks passed!`; `.venv/Scripts/mypy.exe src/impactanalyser` returned `Success: no issues found in 13 source files`. Next acceptance check: native symlink coverage on a capable runner.

## 2026-12-01 — Stages 2–7 / MVP closeout

Owner approved the [Day-30 scope and contracts](day-30-mvp.md) after independent review and reconciliation of the history comparison response. Updated the architecture, feasibility study, history design and roadmap. Six small-input probes recorded actual parser behavior and warm timings. The breaking-change trace is a design walkthrough. In-memory SQLite checks verified schema v1, duplicate ID rejection, JSON round-trip and expiry; the documented HTTP response matches the stored example. No running API or integrated impact engine was tested.

Stage 3 defers Git-history availability and graph-scale measurements to the respective engines. Stage 7 accepts the previously verified wheel scan and Windows junction; native symlink coverage remains deferred to a capable runner (WinError 1314). ADR-006 remains proposed. Next recommended slice: local Stage 8 revision resolution on a synthetic two-commit repository.
