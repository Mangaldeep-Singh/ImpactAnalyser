"""Read source observations from immutable Git blobs."""

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from impactanalyser.core.models import AdapterResult, ParseFailure
from impactanalyser.core.observations import Observations
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import Diagnostic
from impactanalyser.history.replay import replay_schema
from impactanalyser.languages.registry import (
    MAX_REVISION_BYTES,
    MAX_SOURCE_BYTES,
    REGISTRY,
    REGULAR_MODES,
    SourceFamily,
    classify_source,
    source_candidate,
    tree_entries,
    validate_languages,
)
from impactanalyser.linking.resolver import LinkedSnapshot, link_adapters
from impactanalyser.scanners.ecmascript import analyze_ecmascript
from impactanalyser.scanners.java import analyze_java
from impactanalyser.scanners.migration.adapter import analyze_migration
from impactanalyser.scanners.ml.artifacts import analyze_config, analyze_dbt, analyze_notebook
from impactanalyser.scanners.openapi.adapter import analyze_openapi
from impactanalyser.scanners.oracle.source import analyze_oracle
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres, analyze_relational


@dataclass(frozen=True)
class SourceSnapshot:
    linked: LinkedSnapshot
    results: tuple[AdapterResult, ...]
    diagnostics: tuple[Diagnostic, ...]
    sources: dict[str, str]
    parse_failures: tuple[ParseFailure, ...] = ()


def _analyze(
    source: str,
    name: str,
    context: dict[str, str] | None = None,
    *,
    family: SourceFamily | None = None,
) -> AdapterResult | None:
    family = family or classify_source(name, source, context or {})
    if family is None:
        return None
    if family.framework:
        return analyze_migration(
            source, name, family.framework, family.dialect, available_files=frozenset(context or {})
        )
    if family.key in {"python", "feature_store"}:
        return analyze_python(source, Path(name))
    if family.key in {"typescript", "javascript"}:
        return analyze_ecmascript(source, name)
    if family.key == "java":
        return analyze_java(source, name)
    if family.key == "notebook":
        return analyze_notebook(source, name)
    if family.key == "dbt":
        return analyze_dbt(source, name)
    if family.key == "ml_config":
        return analyze_config(source, name)
    if family.key == "oracle_plsql":
        return analyze_oracle(source, name)
    if family.key in {"mysql", "tsql"}:
        return analyze_relational(source, name, family.dialect)
    if family.key == "postgresql":
        if family.dialect == "conflict":
            observations = Observations("snapshot", name, source)
            observations.unknown(1, "snapshot.dialect_conflict", "Conflicting SQL dialect signals")
            return observations.result()
        return analyze_postgres(source, name)
    if family.key == "openapi":
        return analyze_openapi(source, name)
    return None


def read_snapshot(
    reader: GitReader,
    sha: str,
    *,
    languages: Collection[str] | None = None,
) -> SourceSnapshot:
    issues: list[Diagnostic] = []
    context = {}
    total = 0
    for name, mode, oid, size in tree_entries(reader, sha):
        if not source_candidate(Path(name)):
            continue
        if (
            mode not in REGULAR_MODES
            or size > MAX_SOURCE_BYTES
            or total + size > MAX_REVISION_BYTES
        ):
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
            data = reader.raw_blob(oid)
            if b"\0" in data:
                issues.append(Diagnostic(
                    rule_id="snapshot.binary", file=name, reason="Source blob is binary",
                ))
                continue
            context[name] = data.decode("utf-8-sig")
        except (UnicodeError, HistoryError) as exc:
            issues.append(
                Diagnostic(
                    rule_id="snapshot.git_object" if isinstance(exc, HistoryError)
                    else "snapshot.encoding",
                    file=name,
                    reason=f"Source analysis unavailable ({type(exc).__name__})",
                )
            )
            continue
    return analyze_snapshot(context, issues, languages=languages)


def analyze_snapshot(
    context: dict[str, str],
    issues: list[Diagnostic],
    *,
    languages: Collection[str] | None = None,
) -> SourceSnapshot:
    selected = validate_languages(languages) if languages is not None else None
    items = []
    failures = []
    sources = {}
    for name, source in context.items():
        family = None
        try:
            family = classify_source(name, source, context)
            if family is None:
                continue
            if selected is not None and family.key not in selected:
                issues.append(
                    Diagnostic(
                        rule_id="snapshot.language_scope",
                        file=name,
                        reason=(
                            f"{REGISTRY[family.key].label} excluded by the requested language scope"
                        ),
                    )
                )
                continue
            result = _analyze(source, name, context, family=family)
        except (RecursionError, ValueError) as exc:
            notebook = family is not None and family.key == "notebook"
            if notebook:
                failures.append(
                    ParseFailure(
                        path=name,
                        parser="notebook",
                        error_type=type(exc).__name__,
                        message="Notebook document could not be parsed",
                    )
                )
            issues.append(
                Diagnostic(
                    rule_id="ml.notebook_parse" if notebook else "snapshot.unavailable",
                    file=name,
                    reason=f"Source analysis unavailable ({type(exc).__name__})",
                )
            )
            continue
        if result is not None:
            items.append(result)
            sources[name] = source
    if not items and not any(issue.rule_id == "snapshot.language_scope" for issue in issues):
        issues.append(Diagnostic(rule_id="snapshot.empty", reason="No supported source artifacts"))
    if items:
        try:
            items.append(replay_schema(items, sources))
        except RecursionError:
            issues.append(
                Diagnostic(rule_id="migration.replay", reason="Migration ordering exceeded limit")
            )
    return SourceSnapshot(
        link_adapters(items), tuple(items), tuple(issues), sources, tuple(failures)
    )
