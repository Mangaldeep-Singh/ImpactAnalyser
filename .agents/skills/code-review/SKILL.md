---
name: code-review
description: Review an implementation diff for actionable correctness or compatibility regressions.
---

# Code Review

Identify behavioral regressions introduced by a proposed change.

## Workflow

Trace changed contracts to callers. For each candidate issue, identify triggering input, prior behavior, new behavior and impact. Check whether an existing test exercises that path.

## Expected output

Prioritized findings with changed file and line, triggering scenario and consequence, followed by verification gaps.

## Verification

Discard findings contradicted by guards or callers. Distinguish executed checks from conclusions reached by inspection.
