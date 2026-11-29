---
name: systematic-debugging
description: Diagnose an observed exception, wrong finding, or nondeterministic report when the cause is unknown.
---

# Systematic Debugging

Identify the first stage where actual behavior diverges from expected behavior.

## Workflow

Capture the invocation, environment, and smallest local fixture. Compare walker, classifier, parser, linker, and renderer outputs as applicable. Change one variable per probe and retain counterexamples.

## Expected output

A reproducible case, first divergent stage, evidence for the cause, and a regression check.

## Verification

Repeat the failing observation and a nearby passing control. Label untested explanations as hypotheses.
