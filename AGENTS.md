# ImpactAnalyser — contributor instructions

## Product and safety boundary

Build a maintainable change-impact analyzer whose findings can be checked against source. Prioritize correctness and explicit uncertainty. The initial product reads local artifacts only. Never execute scanned code, hooks, SQL or migrations, modify scanned repositories, or access production databases or credentials. Treat external inputs as untrusted. Validate paths, API inputs and uploads, handle temporary files safely, minimize sensitive logs and review dependency vulnerabilities. Document telemetry or external transmission before introducing it.

## Plan and design

- Work on one approved major stage at a time using the [roadmap](docs/roadmap.md). Identify the user workflow, functional and nonfunctional requirements, affected interfaces, dependencies, risks, unsupported cases and observable acceptance criteria. Inspect current code and tests before stating a concise plan. Resolve material ambiguity before implementation.
- Follow the [architecture](docs/architecture.md) and [decision register](docs/adr/README.md). Preserve public compatibility unless a breaking change is approved and documented. Propose major design changes with alternatives and consequences before implementation.
- Keep the core deterministic. Isolate adapters, emit shared Pydantic contracts with dialect-aware canonical IDs, and resolve references in a separate linker. Version external reports. Each dependency finding needs source evidence and certainty (confirmed, inferred or unknown). Keep confidence separate, propagate weakest-hop certainty and distinguish Git provenance from current source evidence.
- Report unsupported SQL and Oracle PL/SQL constructs and coverage limits. Use AI only for bounded interpretation and planning based on structured findings.

## Implement and verify

- Include the sibling ClearLedger checkout in local pytest runs as a read-only inventory testbed. Report a skip if it is unavailable. Never run its scripts or initialize its Git scenarios.
- For every verification command, including targeted tests, retries, lint and type checks, run `python scripts/log_check.py "expected outcome" executable arguments...` from the project environment. Link the generated local log in the completion report. Choose checks that emit summaries and diagnostics without dumping scanned source, secrets or raw inventory. Keep logs in the ignored `test-logs/` directory.

- Deliver the smallest coherent vertical slice. Use focused, typed modules and meaningful names. Avoid unrelated edits, unnecessary dependencies, premature abstractions, fake implementations and silent fallbacks. Handle failures explicitly and expose partial analysis.
- Follow the [testing strategy](docs/testing.md). Test every parser, analyzer and risk rule, including positive, negative and unsupported inputs. Add integration, boundary, regression, property and end-to-end cases as applicable. Use controlled synthetic inputs and test databases.
- Use configured lint, formatting, type, coverage and dependency checks as appropriate. Never weaken checks to pass. Bound resource use on large repositories. Consider incremental work where practical; measure parsing and graph traversal separately before adding caching or parallelism. Record workload, limits and deterministic output checks.

## Stage gates and Definition of Done

- Small verified tasks within an approved stage may proceed autonomously. Update stage status against evidence after each task. Record dependencies and blockers; preserve design and testing gates. Obtain approval for major architecture or scope changes, destructive actions, history changes, pushes and external deployments. The initial-release production database prohibition applies throughout.
- Close a task when acceptance criteria are met, the result is integrated, relevant tests, lint and type checks pass, errors and security/performance implications have been reviewed, documentation reflects behavior and limitations, and a reviewed focused local commit exists. Report skipped checks explicitly.
- Maintain README usage, roadmap status, architecture, feasibility limits, ADRs, testing strategy, chronological development log and changelog with relevant changes. Distinguish observed working-tree behavior, committed functionality and planned work.

## Git and reporting

- Target the ImpactAnalyser GitHub repository with main as stable branch. Use named feature branches; direct main commits require explicit instruction. Preserve unrelated work, identity and authentication settings. Never commit credentials, tokens, keys, local databases, dumps or generated clutter.
- Make small Conventional Commits after each verified feature slice, regression fix, refactor or coherent documentation change. About 30–90 minutes is a guideline; commit earlier at a meaningful boundary. Avoid empty, misleading or knowingly broken commits. Include tests with behavior changes.
- Inspect status and complete diff, review new files and sensitive data, run relevant checks, stage only intended changes, inspect the cached diff, commit, then verify history and status. Never amend, rewrite, force push, hard reset or destructively check out without explicit approval. Push only with explicit authorization; confirm synchronization from a successful push.
- Report stage/task ID, requirements delivered, files and decisions, exact checks/results, security and performance considerations, limitations, commit hashes, branch, worktree and synchronization status, roadmap status and next task. Never fabricate measurements, test results, dependencies or historical records.
