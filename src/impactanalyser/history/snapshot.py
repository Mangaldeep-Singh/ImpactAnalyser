"""Read source observations from immutable, unfiltered Git blobs."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.history.dialect import source_dialect
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import Diagnostic
from impactanalyser.history.replay import replay_schema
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


def _is_openapi(source: str, path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix not in {".yaml", ".yml", ".json"}:
        return False
    if path.stem.lower() in {"openapi", "swagger"}:
        return True
    if suffix == ".json":
        if '"openapi"' not in source:
            return False
        try:
            data = json.loads(source)
        except (ValueError, RecursionError):
            return bool(re.match(r'^\s*\{\s*"openapi"\s*:', source))
        return isinstance(data, dict) and "openapi" in data
    return bool(re.search(r'(?m)^(?:openapi|["\']openapi["\'])\s*:', source))


def _analyze(
    source: str,
    name: str,
    context: dict[str, str] | None = None,
) -> AdapterResult | None:
    path = Path(name)
    suffix = path.suffix.lower()
    framework = migration(path, source)
    dialect = (
        source_dialect(name, source, context or {}, framework)
        if framework or suffix == ".sql"
        else "unknown"
    )
    if framework:
        return analyze_migration(
            source, name, framework, dialect, available_files=frozenset(context or {})
        )
    if suffix == ".py":
        return analyze_python(source, path)
    if suffix in {".pks", ".pkb", ".pls"} or (suffix == ".sql" and dialect == "oracle"):
        return analyze_oracle(source, name)
    if suffix == ".sql":
        if dialect == "conflict":
            observations = Observations("snapshot", name, source)
            observations.unknown(1, "snapshot.dialect_conflict", "Conflicting SQL dialect signals")
            return observations.result()
        return analyze_postgres(source, name)
    if _is_openapi(source, path):
        return analyze_openapi(source, name)
    return None


def read_snapshot(reader: GitReader, sha: str) -> SourceSnapshot:
    items = []
    issues = []
    sources = {}
    context = {}
    total = 0
    for name, mode, oid, size in reader.tree_files(sha):
        path = Path(name)
        if EXCLUDED.intersection(path.parts[:-1]) or (
            path.suffix.lower() not in {*TYPES, ".xml"} and path.name != "alembic.ini"
        ):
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
            context[name] = reader.raw_blob(oid).decode("utf-8-sig")
        except (UnicodeError, HistoryError, RecursionError, ValueError) as exc:
            issues.append(
                Diagnostic(
                    rule_id="snapshot.unavailable",
                    file=name,
                    reason=f"Source analysis unavailable ({type(exc).__name__})",
                )
            )
            continue
    for name, source in context.items():
        try:
            result = _analyze(source, name, context)
        except (RecursionError, ValueError) as exc:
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
    else:
        try:
            items.append(replay_schema(items, sources))
        except RecursionError:
            issues.append(
                Diagnostic(rule_id="migration.replay", reason="Migration ordering exceeded limit")
            )
    return SourceSnapshot(link_adapters(items), tuple(items), tuple(issues), sources)
