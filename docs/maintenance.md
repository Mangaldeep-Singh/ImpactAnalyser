# Maintenance and release procedures

Review open regressions at each release candidate. Recheck the ClearLedger
expected-result matrix before accepting an adapter or linker change.
Track the platform, reproducer, severity, owner when assigned, and
verification needed to close each issue. The
[roadmap](roadmap.md) records hosted-runner and native Windows symlink
verification and the remaining release gates.

## Triage a regression

1. Capture analyzer version, platform, base/head SHAs, coverage and the
   affected finding or diagnostic IDs. Keep logs and source evidence local
   unless sharing is authorized.
2. Reproduce using the smallest synthetic repository and commit pair.
   Assert the expected certainty, provenance, diagnostic and exit code.
3. Fix the first divergent surface. Recheck CLI, API and dashboard
   interpretation when the shared contract changes.
4. Run the [test strategy](testing.md) through `scripts/log_check.py`.
   Record skips, exact outputs, the reviewed commit and the regression
   fixture in the [development log](development-log.md).

## Add language or dialect coverage

Register file detection and display metadata in the language registry.
Emit canonical IDs, source evidence and explicit unknown boundaries
through the adapter contract. Resolve cross-adapter references in the
linker. Test declaration, reference, invalid input, ambiguous scoping,
deterministic ordering and coverage reporting. Add a title and canonical
example to the user guide. Advance the source cache generation for changes
that can alter stored observations.

## Maintain ClearLedger

Use ClearLedger as a read-only local acceptance fixture by default.
For explicitly approved fixture updates, create a new fixture branch or
disposable checkout from the documented baseline. Use synthetic schema and
code. Preserve existing scenario refs, record the new tip and expected
findings, and rerun the original profiles and branch comparisons before
adopting the scenario. Keep test databases, logs and generated reports
outside that checkout.

## SQLite compatibility and retention

Keep v1 report fields readable and preserve exact archived JSON. Use
additive optional metadata for compatible changes. Reject unsupported
future database and report schemas. Test the legacy one-table archive
and the current report and audit model. Write rebuilds to a new path
and compare outputs before changing a consumer's configuration. Expired
report rows can be pruned with `history prune`. Preserve the audit or
archive under the local team's retention policy. See [ADR-006](adr/0006-git-history-index.md).

## Verify a release

1. Verify the full suite, lint, type checking, ClearLedger comparisons and
   the [security and performance budgets](security-and-performance.md).
2. Install `build` and `hatchling` in the development environment. Run
   `python scripts/log_check.py "Clean-install verification passes" python scripts/smoke_release.py --tag v0.1.0`,
   substituting the proposed tag. The command builds the wheel from the
   sdist, verifies version metadata, installs into a disposable environment,
   exercises the entry points and removes the environment.
3. Record independent review and platform-specific results. The CI matrix
   runs on Linux, Windows and macOS at the minimum and current tested
   Python versions. Retain the hosted run links when available.
4. Update release notes and package version together. Create and push the
   tag only after explicit authorization. The tagged workflow checks the
   tag against the wheel metadata and uploads verification artifacts.
   Publication to a package registry or deployment is separately authorized.
