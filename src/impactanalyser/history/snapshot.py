"""Read source observations from immutable, unfiltered Git blobs."""

from dataclasses import dataclass
from pathlib import Path

from impactanalyser.core.models import AdapterResult
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import Diagnostic
from impactanalyser.inventory import EXCLUDED, TYPES, migration
from impactanalyser.linking.resolver import LinkedSnapshot, link_adapters
from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


@dataclass(frozen=True)
class SourceSnapshot:
    linked: LinkedSnapshot
    results: tuple[AdapterResult, ...]
    diagnostics: tuple[Diagnostic, ...]
    sources: dict[str, str]


def _analyze(source: str, name: str) -> AdapterResult | None:
    path = Path(name)
    suffix = path.suffix.lower()
    framework = migration(path, source)
    if framework:
        dialects = {"oracle", "postgres"}.intersection(p.lower() for p in path.parts[:-1])
        dialect = next(iter(dialects)) if len(dialects) == 1 else "unknown"
        return analyze_migration(source, name, framework, dialect)
    if suffix == ".py":
        return analyze_python(source, path)
    if suffix in {".pks", ".pkb", ".pls"} or (
        suffix == ".sql" and "oracle" in (p.lower() for p in path.parts[:-1])
    ):
        return analyze_oracle(source, name)
    if suffix == ".sql":
        return analyze_postgres(source, name)
    if "openapi" in path.stem.lower() or (
        suffix in {".yaml", ".yml", ".json"} and "openapi" in source[:4096]
    ):
        return analyze_openapi(source, name)
    return None


def read_snapshot(reader: GitReader, sha: str) -> SourceSnapshot:
    items = []
    issues = []
    sources = {}
    total = 0
    for name, mode, oid, size in reader.tree_files(sha):
        path = Path(name)
        if EXCLUDED.intersection(path.parts[:-1]) or path.suffix.lower() not in {*TYPES, ".xml"}:
            continue
        if mode not in {"100644", "100755"} or size > 2_000_000 or total + size > 32_000_000:
            issues.append(
                Diagnostic(
                    rule_id="snapshot.skipped",
                    file=name,
                    reason="Non-regular entry or snapshot byte budget exceeded",
                )
            )
            continue
        total += size
        try:
            source = reader.raw_blob(oid).decode("utf-8-sig")
            result = _analyze(source, name)
        except (UnicodeError, HistoryError, RecursionError, ValueError) as exc:
            issues.append(
                Diagnostic(
                    rule_id="snapshot.unavailable",
                    file=name,
                    reason=f"Source analysis unavailable ({type(exc).__name__})",
                )
            )
            continue
        if result is not None:
            items.append(result)
            sources[name] = source
    if not items:
        issues.append(Diagnostic(rule_id="snapshot.empty", reason="No supported source artifacts"))
    return SourceSnapshot(link_adapters(items), tuple(items), tuple(issues), sources)
