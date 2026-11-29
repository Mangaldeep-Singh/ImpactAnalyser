# Testing strategy

From the repository root with Python 3.12+ and the development environment activated:

```sh
python -m pip install -e ".[dev]"
python -m pytest -q -rs
python -m pytest --cov=impactanalyser --cov-report=term-missing
python -m ruff check .
python -m mypy src/impactanalyser
```

pytest discovers tests under tests/ with src on its path. mypy is a development dependency; a project-specific strictness baseline is pending. Record interpreter, commit, dirty-tree context, exact commands and skips. A skipped platform test leaves that behavior unverified there.

| Layer | Current evidence | Required strategy as components mature |
|---|---|---|
| Unit, parser and adapter contract | Python definitions, ID folding, certainty and working-tree inventory tests | Test positive, malformed and unsupported inputs per extraction rule; assert evidence locations, canonical IDs and certainty. |
| Resolution and graph | Exact and ambiguous references, downstream traversal | Test case-sensitive collisions, cycles, parallel edges and traversal direction using independently specified expected consumers. |
| Integration, CLI and end-to-end | Working-tree Typer tests exercise temporary checkout → report, failures and exit codes | Add installed-entry-point and multi-adapter change-to-impact scenarios. API contract tests follow service implementation. |
| Git history | Planned | Build disposable repositories with merges, renames, missing bases and shallow history; verify provenance. |
| Regression and property checks | Deterministic inventory comparison | Retain a minimized synthetic fixture per defect. Permute inputs and assert invariant output, using parametrization before adding dependencies. |
| Security | Read-error simulations and conditional link-loop test | Exercise links, junctions, bounded reads and inert source; verify no repository writes, secret leakage or unintended execution. |
| Performance | No recorded benchmark baseline | Fix workload, interpreter and graph shape; report elapsed-time spread, peak memory and output equivalence. |

Use synthetic repositories and supplied schema/API artifacts. Keep credentials and production data out of fixtures. CI configuration is pending. Use the [strategy template](templates/testing-strategy-template.md) for stage-specific gates.
