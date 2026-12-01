---
name: task-orchestrator
description: Turn plain-English development requirements into scoped prompts, coordinate specialist work after user approval, and review the results before handoff.
---

# Task orchestrator

Use this development-time Codex skill to coordinate work in the checkout. ImpactAnalyser's Stage 13 runtime orchestrator is a separate product component.

## Intake and approval

Read the applicable AGENTS.md and inspect the relevant files and working tree. Turn the requested outcome into the fewest independently checkable assignments. Read each selected skill's SKILL.md. Show the full text of every proposed prompt using this compact form:

    Outcome and target skill:
    Inputs and read scope:
    Allowed writes (exact files, or read-only):
    Constraints, dependencies and non-goals:
    Deliverable, acceptance checks and evidence to return:
    Worker controls: no Git writes, no further delegation; report scope conflicts.

Show execution order and parallel groups. Pause before non-trivial implementation or architecture changes unless the user explicitly asks to run straight through and project approvals are satisfied.

**Dispatch gate:** After showing the exact prompt or batch, ask for “go” and wait for the user's subsequent reply. Only then dispatch that prompt or batch. This applies to a single worker, read-only fan-out, reviewers and correction prompts, including follow-ups to existing workers. An earlier “go”, silence or “run straight through” cannot authorize a later dispatch. Re-display changed prompts for a new “go”. Never dispatch while waiting.

## Route by deliverable

| Requested outcome | Target skill |
|---|---|
| Map checkout contents and scan scope | `repository-analysis` |
| Report stage readiness and next work item | `project-status` |
| Plan implementation across interfaces | `implementation-planner` |
| Explain an observed failure | `systematic-debugging` |
| Implement behavior with a regression test | `test-driven-development` |
| Attribute runtime or memory cost | `performance-profiling` |
| Verify a wheel, installation or entry point | `python-packaging` |
| Trace consumers of one changed symbol | `dependency-tracing` |
| Design graph representation, resolution or traversal | `dependency-graph-engineering` |
| Extract evidence from dialect-specific source | `multi-dialect-sql-analysis` |
| Compare schema changes and compatibility | `schema-impact` |
| Plan a staged migration and rollback | `migration-planning` |
| Assess an untrusted-input boundary | `security-audit` |
| Challenge a dependency claim or generated test | `verification` |
| Independently review the delivered change | `code-review` |

## Execute, review and report

Use the session's available delegation tools after approval. Parallelize independent read-only tasks or assign disjoint writable files to workers. Serialize tasks when one reads another's in-flight edits, shares generated outputs, or depends on another result. If scopes collide, stop the affected work and revise the assignment. If spawning is unavailable, execute prompts serially in the current session using the same skills and implementation approval gate.

After workers finish, inspect actual files, diffs and evidence against each acceptance criterion. Always perform a separate read-only review pass using `code-review`. Give an approved independent reviewer the requirements and actual result; in sequential mode, re-examine them in a separate pass and disclose that the same agent reviewed. For a report-only task check its claims against source evidence.

When code or tests change, the orchestrator runs pytest, Ruff on src and tests, and mypy on src/impactanalyser with the project environment. For other artifacts run the relevant validation. Return incomplete work to its worker once with the unmet criterion and required evidence (apply the dispatch gate); in sequential mode make one scoped correction locally. Repeat review and affected checks. If still incomplete, escalate with the remaining failure.

Only the orchestrator stages and commits verified changes following AGENTS.md. A push requires explicit user authorization. Report what passed, unresolved findings, changes and local commit state.
