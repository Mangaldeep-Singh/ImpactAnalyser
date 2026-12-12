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
| Integration, CLI and end-to-end | Seven disposable repositories exercise CLI, SQLite, FastAPI, Streamlit, synthesis, migration, sign-off and CI/SARIF | Keep finding, revision and gate counts identical across surfaces. Exercise the installed wheel separately. |
| Git history | Disposable revision fixtures and a measured cold/warm benchmark | Recheck the [Stage 8 contract](git-history-engine.md), including lifecycle events, report expiry and partial coverage. |
| Regression and property checks | Deterministic inventory comparison | Retain a minimized synthetic fixture per defect. Permute inputs and assert invariant output, using parametrization before adding dependencies. |
| Security | Read-only checkout snapshots, benign helper tripwires, path controls, budget and encoding fixtures | Verify no checkout writes, secret leakage in errors or unintended execution. Record the native symlink gate separately. |
| Performance | Recorded cold/warm history, parser, reverse graph and caller data | Meet the [scale budgets](security-and-performance.md) and preserve output equivalence. |

Use synthetic repositories and supplied schema/API artifacts. Keep credentials
and production data out of fixtures. Hosted Windows, Linux and macOS runs
passed on the `2722684` release checkpoint. Use the
[strategy template](templates/testing-strategy-template.md) for stage-specific gates.

### Stage 8 acceptance fixtures

| Fixture | Expected observation |
|---|---|
| Shallow clone; subsequently deepen | Missing parent is reported as partial; after deepening, results equal a cold rebuild. |
| Detached HEAD | Report resolves the SHA and emits a null branch. |
| Rename and deletion | Both rename paths are retained; a deleted definition is read from the parent blob. |
| Two-parent merge | First-parent and all-parent modes label the comparison base; frequency deduplicates child commits. |
| Missing revision or merge base | Required comparison exits 1 with a diagnostic; missing optional blame yields partial coverage. |
| Two files repeatedly changed together | Frequency and blame appear only as historical evidence. Source graph edges and certainty match a source-only run. |
| Interrupted index update or changed ref | Restart matches a cold analysis; stale generations cannot leak into the selected ref. |

## Local ClearLedger acceptance run

Place the ClearLedger testbed beside the ImpactAnalyser checkout. The normal pytest suite includes its read-only inventory check. The check expects Python, SQL, Oracle and OpenAPI artifacts, three migration frameworks, and recovery from the testbed's intentional encoding and syntax errors. A missing sibling produces a visible skip.

From the ImpactAnalyser root on Windows:

```powershell
.venv/Scripts/python.exe scripts/log_check.py "Expect ClearLedger inventory and the regression suite to pass" .venv/Scripts/python.exe -m pytest -v -rs
```

The runner prints the local log path before execution and returns the child exit code. Each run has a separate file, including retries. Review the command, expected outcome, combined output and exit code there.
