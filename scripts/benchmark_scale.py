"""Measure parser throughput, reverse reachability and repository caller lookup."""

import json
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmark_history import git

from impactanalyser.core.graph import DependencyGraph
from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode, EvidenceRecord
from impactanalyser.history.callers import lookup_callers
from impactanalyser.history.snapshot import _analyze

SOURCES = {
    "source.py": 'def resolve(value):\n    return value + 1\n',
    "query.sql": "CREATE TABLE public.accounts (account_id int);",
    "proc.pks": "CREATE OR REPLACE PACKAGE DATA_SOURCE AS PROCEDURE RUN_QUERY; END;",
    "source.ts": "export function resolve(value: number) { return value + 1; }",
    "Source.java": "public class Source { int resolve(int value){ return value + 1; } }",
    "openapi.yaml": "openapi: 3.0.3\npaths:\n  /accounts:\n    get:\n      responses: {}\n",
    "source.ipynb": '{"cells":[{"cell_type":"code","source":["def resolve(): return 1"]}]}',
}


def parsers() -> dict[str, object]:
    times = []
    count = 40 * len(SOURCES)
    baseline = {
        file: _analyze(source, file).model_dump_json()   # Each fixture is supported.
        for file, source in SOURCES.items()
    }
    for _ in range(3):
        start = perf_counter()
        for _ in range(40):
            for file, source in SOURCES.items():
                result = _analyze(source, file)
                assert result is not None and result.model_dump_json() == baseline[file]
        times.append(perf_counter() - start)
    rate = count / median(times)
    assert rate >= 50, "Parser throughput below the workstation smoke budget"
    return {"artifacts_per_run": count, "median_files_per_second": round(rate, 2),
            "seconds": [round(value, 3) for value in times], "deterministic": True}


def graph_paths() -> dict[str, object]:
    graph = DependencyGraph()
    total = 2_401
    branch = 6
    evidence = EvidenceRecord(
        file="graph.py", line=1, snippet="fixture()", adapter="synthetic",
        rule_id="fixture.requires", certainty=Certainty.CONFIRMED,
    )
    for index in range(total):
        graph.add_node(DependencyNode(
            id=f"node-{index}", name=str(index), node_type="function",
            source_file="graph.py", evidence=[evidence],
        ))
    for index in range(1, total):
        graph.add_edge(DependencyEdge(
            source_id=f"node-{index}", target_id=f"node-{(index - 1) // branch}",
            relationship="calls", certainty=Certainty.CONFIRMED, confidence=1, evidence=[evidence],
        ))
    times = []
    fingerprint = None
    for _ in range(3):
        start = perf_counter()
        paths = graph.impact_paths("node-0")
        times.append(perf_counter() - start)
        assert len(paths) == total - 1
        observed = tuple((name, len(path)) for name, path in sorted(paths.items()))
        assert fingerprint is None or fingerprint == observed
        fingerprint = observed
    assert max(times) < 8, "Reverse graph traversal exceeded eight seconds"
    return {"nodes": total, "edges": total - 1, "consumers": len(paths),
            "seconds": [round(value, 3) for value in times], "deterministic": True}


def callers() -> dict[str, object]:
    count = 150
    with TemporaryDirectory() as directory:
        repo = Path(directory)
        git(repo, "init", "-b", "main")
        (repo / "chain.py").write_text(
            "def start(): return 0\n" + "".join(
                f"def use_{index}(): return {target}()\n"
                for index in range(count)
                for target in ("start" if index < 15 else f"use_{index - 15}",)
            ),
            encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "Caller fixture")
        times = []
        fingerprint = None
        for _ in range(3):
            start = perf_counter()
            report = lookup_callers(repo, "py://chain:start")
            times.append(perf_counter() - start)
            assert len(report.callers) == count and len(report.direct_calls) == 15
            observed = report.model_dump_json()
            assert fingerprint is None or fingerprint == observed
            fingerprint = observed
    assert max(times) < 20, "Full caller lookup exceeded twenty seconds"
    return {"callers": count, "direct": 15, "seconds": [round(value, 3) for value in times],
            "deterministic": True}


if __name__ == "__main__":
    print(json.dumps({
        "os": platform.system(), "python": platform.python_version(),
        "parsers": parsers(), "reverse_graph": graph_paths(), "caller_lookup": callers(),
    }, sort_keys=True))
