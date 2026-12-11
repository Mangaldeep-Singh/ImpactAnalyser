# Release security and performance evidence

## Security checks

The checkout is a read-only input. Git uses bounded subprocesses, literal
pathspecs, raw blobs and no optional locks. The local reader disables hooks,
filesystem monitors, external diff helpers and text conversion. Git filters
receive no checkout operation. Working-tree reads refuse links and verify
source containment at the opened file. FastAPI validates the selected
checkout and its Git metadata against the configured scope.

The release fixtures compare checksums and mtimes of the entire disposable
checkout, including the Git index and metadata, after CLI and API analysis,
preview, context reads and export requests. Benign helper tripwires never
ran. The fixtures cover out-of-root API and dashboard paths, invalid
evidence paths, CLI output placement, malformed languages and notebooks,
non-UTF-8 data, binaries, and oversized artifacts. The tested 400 and 503
responses contain no internal checkout or SQLite location. Existing
platform link and Git-history fixtures extend these checks.

The focused run returned `10 passed in 79.43s (0:01:19)` with warnings
treated as errors. Log `test-logs/20261211T171159Z-03f4e1d4.log`.
These are regression checks on supplied scenarios. Escaped HTML
and Markdown can still contain legitimate evidence or review rationale.
Check report visibility before sharing. See the [threat model](threat_model.md).

## Benchmark method and budgets

Both tools use synthetic inputs and a temporary workspace. Timed samples
exclude fixture generation. They assert deterministic behavior as well as
broad workstation smoke budgets. They do not establish production latency
guarantees or performance on a different runner.

| Workload | Budget | Windows, Python 3.15.0 |
|---|---|---|
| 24 Git commits and 25 source files per revision. One cold query, one first indexed query, three warmed queries | Cold and initial index build under 300 s each. Each warm query under 30 s. Warm median below cold. SQLite file below 64 MB. | Cold 60.868 s, initial index build 58.936 s, warm 0.838/0.835/0.817 s (median 0.835 s), SQLite 1,961,984 bytes. |
| Seven parser families, 280 static artifacts per run, with serialization comparison | At least 50 files/s median | 0.278/0.265/0.261 s, 1,058.28 files/s median. |
| Reverse traversal from one node in a 2,401-node, 2,400-edge graph | Under 8 s per run and exactly 2,400 consumers | 0.101/0.095/0.091 s. |
| Full caller lookup including local Git and parsing, 150 upstream callers, 15 direct | Under 20 s per run | 0.847/0.788/0.782 s. |

The cold and warm reports matched exactly, including 24 occurrences and
two lifecycle events. The history benchmark also proved expiry cleanup and
partial reporting after introducing parse and size gaps. Parser output,
reverse paths and caller reports were deterministic in all three samples.

Run from the project environment:

```powershell
python scripts/log_check.py "History parity, expiry and performance budgets pass" python scripts/benchmark_history.py
python scripts/log_check.py "Parser, graph and caller budgets pass" python scripts/benchmark_scale.py
```

Logs `test-logs/20261211T171159Z-f81862a1.log` (history) and
`test-logs/20261211T171159Z-5d429682.log` (parser, graph and callers).

## Post-review rerun

The same workloads passed on `c00d080` with Windows and Python 3.15.0.

| Workload | Observed result |
|---|---|
| History | Cold 35.664 s, index build 47.972 s, warm 1.147/1.144/1.212 s (median 1.147 s), SQLite 1,961,984 bytes. Exact cold/warm equality with 24 occurrences and two lifecycle events. One expired report pruned and partial coverage verified. |
| Parsers | 0.141/0.160/0.159 s, 1,762.02 files/s median across 280 artifacts. |
| Reverse graph | 0.048/0.052/0.057 s for 2,400 consumers in a 2,401-node graph. |
| Caller lookup | 0.443/0.485/0.471 s for 150 upstream callers, 15 direct. |

Logs `test-logs/20261211T173732Z-1cfd73d7.log` (history) and
`test-logs/20261211T173732Z-45806d6a.log` (parser, graph and callers).
