# Changelog

Record user-visible changes under Unreleased. At release, move entries to a version and release date backed by Git evidence. Package metadata declares 0.1.0; this log begins with the governance change.

## Unreleased

### Added

- SDLC roadmap, feasibility assessment, test strategy, development log, decision register and reusable documentation templates.
- Static Python and Oracle caller lookup through the CLI, HTTP API, and dashboard.
- Evidence-backed callable body and Python signature comparisons, plus potential
  effects of changed SQL writes on surviving readers and their callers.
- Working-tree impact previews with bounded local source capture and preview fingerprints.
- Revision-bound manual-gate sign-offs with an append-only local SQLite audit trail.
- Inline evidence diffs, offline HTML and Markdown exports, CI merge policy, and SARIF 2.1.0.
- History expiry pruning, release acceptance tests and recorded local scale benchmarks.
- Multi-platform CI and tagged wheel and sdist verification workflows.
- Callable wildcard, Python identifier, literal text and regular-expression search
  across committed source in the dashboard and local HTTP API.

### Changed

- Consolidated contributor instructions and clarified architecture implementation status.
- Comparison reports carry finding kinds and optional writer evidence. Legacy
  v1 stored reports remain readable.

### Fixed

- Blast-radius graph labels use the active dashboard text color.
- Hosted Unix mypy checks and wheel smoke tests in fresh builder environments.

### Security

- Repository analysis isolates binary blobs, and report and SARIF file exports refuse destinations inside the scanned checkout.

### Deprecated

### Removed
