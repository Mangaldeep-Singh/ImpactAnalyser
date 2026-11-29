---
name: project-status
description: Report ImpactAnalyser implementation progress by roadmap stage, identify verified and uncertain claims, and recommend the next work item for the 30-day build goal.
---

# Project status

Use for a progress check, stage readiness review, or a “what should we do next?” request about the build. Produce a read-only snapshot.

## Assess each stage

1. Record the as-of date, branch, HEAD and relevant working-tree changes. Read the current roadmap, its acceptance gates and dependencies. Inspect the development log and relevant code, tests or design artifacts. Label previous test results with their revision or date when available.
2. Report every roadmap stage in order unless the user scopes the request. Use columns **Stage | Recorded status | Sure (verified implementation or deliverable) | Not sure (gap and check to resolve it)**. Preserve the roadmap's status vocabulary. Flag any mismatch between the recorded status and the evidence.
3. Cite a path, symbol, commit or observed check for each material claim. Distinguish committed work from local-only work and a passing check from a test merely present on disk. For design stages, assess the required document and review evidence. A planned component or declared dependency alone cannot establish working behavior.
4. State known omissions directly. Reserve “Not sure” for unresolved questions, such as platform coverage after a skipped test. Where a column has no supporting observation, say so. For example, a local CLI implementation can be sure while its clean-install behavior remains uncertain.

## Recommend one next work item

Find the agreed 30-day deliverable and any start or target date in the user's context or project records. Cite the basis for schedule claims. If scope or dates are missing, name the missing information and still give a provisional recommendation using roadmap priorities. Avoid deriving a deadline from the first commit or treating all stages as due in 30 days.

Choose the smallest verifiable item that advances the agreed deliverable within the approved stage. Prefer closing a prerequisite or resolving an acceptance-critical uncertainty when it unlocks downstream work. If approval or external input is the immediate dependency, identify it. End with the stage, concrete action, why it matters to the build, and one observable completion check.
