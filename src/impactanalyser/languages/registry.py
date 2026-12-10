"""Language metadata and committed-tree detection shared by profiling and analysis."""

import json
import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from impactanalyser.history.dialect import source_dialect
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.models import HistoryRecord
from impactanalyser.inventory import EXCLUDED, migration
from impactanalyser.scanners.ml.detection import ml_family

Layer = Literal["database", "backend", "frontend", "api", "ml"]
TreeEntry = tuple[str, str, str, int]
MAX_SOURCE_BYTES = 2_000_000
MAX_REVISION_BYTES = 32_000_000
REGULAR_MODES = {"100644", "100755"}


@dataclass(frozen=True)
class Language:
    key: str
    label: str
    layer: Layer
    suffixes: frozenset[str]
    detection: str
    supported: bool = True


_LANGUAGES = (
    Language("python", "Python", "backend", frozenset({".py"}), "Python source"),
    Language(
        "postgresql",
        "PostgreSQL SQL",
        "database",
        frozenset({".sql"}),
        "SQL routed to the PostgreSQL adapter",
    ),
    Language(
        "oracle_plsql",
        "Oracle PL/SQL",
        "database",
        frozenset({".sql", ".pks", ".pkb", ".pls"}),
        "Oracle SQL or PL/SQL",
    ),
    Language("mysql", "MySQL", "database", frozenset({".sql"}), "MySQL path or SQL markers"),
    Language(
        "tsql", "SQL Server T-SQL", "database", frozenset({".sql"}), "SQL Server path or markers"
    ),
    Language(
        "openapi",
        "OpenAPI",
        "api",
        frozenset({".yml", ".yaml", ".json"}),
        "OpenAPI filename or top-level document marker",
    ),
    Language(
        "migrations",
        "Database migrations",
        "database",
        frozenset({".py", ".sql", ".pks", ".pkb", ".pls", ".yml", ".yaml", ".json", ".xml"}),
        "Alembic, Flyway or Liquibase path and source conventions",
    ),
    Language("notebook", "Jupyter Notebook", "ml", frozenset({".ipynb"}), "Notebook suffix"),
    Language("dbt", "dbt SQL", "ml", frozenset({".sql"}), "dbt path or static Jinja macros"),
    Language("feature_store", "Feature Store", "ml", frozenset({".py"}), "Feast FeatureView"),
    Language(
        "ml_config",
        "ML Config",
        "ml",
        frozenset({".yaml", ".yml", ".json"}),
        "ML-specific declaration keys",
    ),
    Language(
        "typescript",
        "TypeScript",
        "frontend",
        frozenset({".ts", ".tsx", ".mts", ".cts"}),
        "File suffix",
    ),
    Language(
        "javascript",
        "JavaScript",
        "frontend",
        frozenset({".js", ".jsx", ".mjs", ".cjs"}),
        "File suffix",
    ),
    Language("java", "Java", "backend", frozenset({".java"}), "File suffix"),
    Language("go", "Go", "backend", frozenset({".go"}), "File suffix", False),
    Language("rust", "Rust", "backend", frozenset({".rs"}), "File suffix", False),
    Language(
        "shell",
        "Shell",
        "backend",
        frozenset({".sh", ".bash", ".zsh", ".fish", ".ps1"}),
        "File suffix",
        False,
    ),
)
REGISTRY = {item.key: item for item in _LANGUAGES}
SOURCE_SUFFIXES = frozenset(
    suffix for item in _LANGUAGES if item.supported for suffix in item.suffixes
)
_UNSUPPORTED_BY_SUFFIX = {
    suffix: item.key for item in _LANGUAGES if not item.supported for suffix in item.suffixes
}


class LanguageCount(HistoryRecord):
    key: str
    label: str
    layer: Layer
    file_count: int


class RepositoryProfile(HistoryRecord):
    schema_version: Literal["1.0"] = "1.0"
    commit_sha: str
    supported_languages: tuple[LanguageCount, ...]
    unsupported_languages: tuple[LanguageCount, ...]
    skipped_files: int = 0


@dataclass(frozen=True)
class SourceFamily:
    key: str
    framework: str | None = None
    dialect: str = "unknown"


def validate_languages(languages: Collection[str]) -> frozenset[str]:
    keys = frozenset(languages)
    if keys.difference(item.key for item in _LANGUAGES if item.supported):
        valid = ", ".join(sorted(item.key for item in _LANGUAGES if item.supported))
        raise ValueError(f"Unsupported language filter. Supported keys are {valid}.")
    return keys


def source_candidate(path: Path) -> bool:
    return path.suffix.lower() in SOURCE_SUFFIXES or path.name == "alembic.ini"


def tree_entries(reader: GitReader, sha: str) -> list[TreeEntry]:
    return [
        entry for entry in reader.tree_files(sha) if not EXCLUDED.intersection(Path(entry[0]).parts)
    ]


def _is_openapi(source: str, path: Path) -> bool:
    if path.suffix.lower() not in {".yaml", ".yml", ".json"}:
        return False
    if path.stem.lower() in {"openapi", "swagger"}:
        return True
    if path.suffix.lower() == ".json":
        if '"openapi"' not in source:
            return False
        try:
            data = json.loads(source)
        except (ValueError, RecursionError):
            return bool(re.match(r'^\s*\{\s*"openapi"\s*:', source))
        return isinstance(data, dict) and "openapi" in data
    return bool(re.search(r"""(?m)^(?:openapi|["']openapi["'])\s*:""", source))


def classify_source(name: str, source: str, context: dict[str, str]) -> SourceFamily | None:
    path = Path(name)
    suffix = path.suffix.lower()
    for code_family in ("typescript", "javascript", "java"):
        if suffix in REGISTRY[code_family].suffixes:
            return SourceFamily(code_family)
    framework = migration(path, source)
    dialect = (
        source_dialect(name, source, context, framework)
        if framework or suffix == ".sql"
        else "unknown"
    )
    if framework:
        migration_key = dialect if dialect in {"mysql", "tsql"} else "migrations"
        return SourceFamily(migration_key, framework, dialect)
    if _is_openapi(source, path):
        return SourceFamily("openapi")
    if key := ml_family(path, source):
        return SourceFamily(key)
    if suffix == ".py":
        return SourceFamily("python")
    if suffix in {".pks", ".pkb", ".pls"} or dialect == "oracle":
        return SourceFamily("oracle_plsql", dialect="oracle")
    if suffix == ".sql" and dialect in {"mysql", "tsql"}:
        return SourceFamily(dialect, dialect=dialect)
    if suffix == ".sql":
        return SourceFamily("postgresql", dialect=dialect)
    if _is_openapi(source, path):
        return SourceFamily("openapi")
    return None


def profile_repository(repo: Path, ref: str = "HEAD") -> RepositoryProfile:
    return profile_revision(GitReader(repo), ref)


def profile_revision(reader: GitReader, ref: str) -> RepositoryProfile:
    """Count file families without invoking source adapters or the linker."""
    sha = reader.resolve(ref)
    counts: Counter[str] = Counter()
    context: dict[str, str] = {}
    total = skipped = 0
    for name, mode, oid, size in tree_entries(reader, sha):
        path = Path(name)
        suffix = path.suffix.lower()
        if mode not in REGULAR_MODES:
            skipped += 1
            continue
        if key := _UNSUPPORTED_BY_SUFFIX.get(suffix):
            counts[key] += 1
            continue
        if not source_candidate(path):
            continue
        if suffix in {".ipynb", ".xml"}:
            # These file families can be recognized from their paths.
            context[name] = ""
            continue
        if size > MAX_SOURCE_BYTES or total + size > MAX_REVISION_BYTES:
            skipped += 1
            continue
        total += size
        try:
            context[name] = reader.raw_blob(oid).decode("utf-8-sig")
        except (UnicodeError, HistoryError, OSError):
            skipped += 1
    for name, source in context.items():
        if family := classify_source(name, source, context):
            counts[family.key] += 1
    return RepositoryProfile(
        commit_sha=sha,
        supported_languages=_rows(counts, supported=True),
        unsupported_languages=_rows(counts, supported=False),
        skipped_files=skipped,
    )


def _rows(counts: Counter[str], *, supported: bool) -> tuple[LanguageCount, ...]:
    return tuple(
        LanguageCount(key=item.key, label=item.label, layer=item.layer, file_count=counts[item.key])
        for item in _LANGUAGES
        if item.supported == supported and counts[item.key]
    )
