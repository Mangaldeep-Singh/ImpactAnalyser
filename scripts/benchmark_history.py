"""Generate and benchmark a deterministic, disposable multi-file Git history."""

import argparse
import json
import os
import platform
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.index import HistoryIndex
from impactanalyser.history.source_query import query_symbol

SYMBOL = "pg://public/accounts_view/view"


def git(repo: Path, *args: str) -> None:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", "-c", f"core.hooksPath={os.devnull}", *args],
        check=True, capture_output=True,
        env={**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00",
             "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00"},
    )


def build_repository(repo: Path, commits: int, files: int) -> None:
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / "schema.sql").write_text(
        "CREATE TABLE public.accounts (id int);\n"
        "CREATE VIEW public.accounts_view AS SELECT id FROM public.accounts;\n",
        encoding="utf-8",
    )
    for file in range(files):
        (repo / f"consumer_{file:03}.py").write_text(
            f"def consume_{file}(): return {file}\n", encoding="utf-8",
        )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Initial fixture")
    for change in range(1, commits):
        file = change % files
        (repo / f"consumer_{file:03}.py").write_text(
            f"def consume_{file}(): return {files + change}\n", encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", f"Fixture revision {change}")


def benchmark(root: Path, commits: int, files: int) -> dict[str, object]:
    repo = root / "repo"
    build_repository(repo, commits, files)
    reader = GitReader(repo)
    index = HistoryIndex(root / "history.sqlite", reader)
    start = perf_counter()
    cold = query_symbol(
        reader, "HEAD", SYMBOL, index=None, path=None, since=None, until=None, as_json=True,
    )
    cold_seconds = perf_counter() - start
    start = perf_counter()
    built = index.symbol_history("HEAD", SYMBOL)
    build_seconds = perf_counter() - start
    warm = []
    for _ in range(3):
        start = perf_counter()
        report = index.symbol_history("HEAD", SYMBOL)
        warm.append(perf_counter() - start)
        assert report.model_dump_json() == built.model_dump_json()
    assert json.loads(cold) == built.model_dump(mode="json")
    assert built.coverage == "complete" and len(built.occurrences) == commits
    size = index.path.stat().st_size
    assert median(warm) < cold_seconds, "Warm median did not improve on a disposable cold query"
    assert cold_seconds < 300 and build_seconds < 300 and max(warm) < 30 and size < 64_000_000

    historical = compare_repository(reader, "HEAD^", "HEAD")
    index.save_report(str(historical.report_id), historical.as_json(), 10)
    assert index.prune_expired_reports(now=10) == 1
    assert index.load_report(str(historical.report_id), 0) is None
    (repo / "broken.py").write_bytes(b"def bad(\n")
    (repo / "oversized.sql").write_bytes(b" " * 2_000_001)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Coverage gaps")
    partial = index.symbol_history("HEAD", SYMBOL)
    assert partial.coverage == "partial"
    assert not any(event.child == partial.head_sha for event in partial.events)
    return {
        "python": platform.python_version(), "os": platform.system(), "commits": commits,
        "files_per_revision": files + 1, "cold_seconds": round(cold_seconds, 3),
        "index_build_seconds": round(build_seconds, 3),
        "warm_seconds": [round(value, 3) for value in warm],
        "warm_median_seconds": round(median(warm), 3), "index_bytes": size,
        "occurrences": len(built.occurrences), "events": len(built.events),
        "cold_warm_exact_match": True, "expired_reports_pruned": 1,
        "partial_coverage_verified": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commits", type=int, default=24)
    parser.add_argument("--files", type=int, default=24)
    args = parser.parse_args()
    if not (2 <= args.commits <= 100 and 1 <= args.files <= 500):
        parser.error("use 2–100 commits and 1–500 source files")
    with TemporaryDirectory() as directory:
        print(json.dumps(benchmark(Path(directory), args.commits, args.files), sort_keys=True))
