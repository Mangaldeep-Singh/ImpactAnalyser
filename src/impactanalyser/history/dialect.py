"""Infer a source dialect without opening database connections."""

import re
from pathlib import PurePosixPath

from impactanalyser.scanners.oracle.source import _mask

_ORACLE = re.compile(
    r"\b(?:VARCHAR2|NVARCHAR2|NUMBER|SYSTIMESTAMP|NVL|DBMS_SQL)\b"
    r"|\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:PUBLIC\s+)?(?:SYNONYM|TRIGGER)\b",
    re.I,
)
_POSTGRES = re.compile(r"\b(?:TIMESTAMPTZ|JSONB)\b|\bCREATE\s+SCHEMA\b", re.I)
_URL = re.compile(r"^\s*sqlalchemy\.url\s*=\s*(postgresql|oracle)(?=[:+])", re.I | re.M)
_DBMS = re.compile(r"^\s*--\s*changeset\b[^\n]*\bdbms:(postgresql|oracle)\b", re.I | re.M)


def source_dialect(name: str, source: str, sources: dict[str, str], framework: str | None) -> str:
    path = PurePosixPath(name)
    explicit = {"oracle", "postgres"}.intersection(p.lower() for p in path.parts[:-1])
    markers = set(explicit)
    if path.suffix.lower() == ".sql":
        masked = _mask(source, quotes=True)
        if _ORACLE.search(masked):
            markers.add("oracle")
        if _POSTGRES.search(masked):
            markers.add("postgres")
        for match in _DBMS.finditer(source):
            value = match[1].lower()
            markers.add("postgres" if value == "postgresql" else value)
    if framework == "alembic":
        for parent in path.parents:
            config = sources.get((parent / "alembic.ini").as_posix())
            if config is not None:
                markers.update(
                    "postgres" if value.lower() == "postgresql" else "oracle"
                    for value in _URL.findall(config)
                )
                break
    # Sibling PL/SQL establishes Oracle context at the nearest shared application root.
    ancestor = next(
        (
            PurePosixPath(*path.parts[:i])
            for i, part in enumerate(path.parts)
            if part.lower() in {"alembic", "flyway", "liquibase", "db"}
        ),
        path.parent,
    )
    if ancestor.parts and any(
        candidate.is_relative_to(ancestor) and candidate.suffix.lower() in {".pks", ".pkb", ".pls"}
        for candidate in map(PurePosixPath, sources)
    ):
        markers.add("oracle")
    if path.suffix.lower() == ".sql" and not markers:
        schemas = {
            match[1].upper()
            for other, content in sources.items()
            if PurePosixPath(other).suffix.lower() in {".pks", ".pkb", ".pls"}
            for match in re.finditer(
                r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:PACKAGE|PROCEDURE|FUNCTION)\s+([\w$#]+)\.",
                _mask(content, quotes=True),
                re.I,
            )
        }
        referenced = {
            part.upper()
            for part in re.findall(
                r"\b(?:FROM|JOIN|UPDATE|INTO|TABLE|VIEW)\s+([\w$#]+)\.", masked, re.I
            )
        }
        if schemas & referenced:
            markers.add("oracle")
        if framework == "liquibase":
            for other, content in sources.items():
                candidate = PurePosixPath(other)
                if candidate.parent != path.parent or candidate.suffix.lower() != ".sql":
                    continue
                sibling = _mask(content, quotes=True)
                if _ORACLE.search(sibling):
                    markers.add("oracle")
                if _POSTGRES.search(sibling):
                    markers.add("postgres")
    if len(markers) > 1:
        return "conflict"
    return next(iter(markers), "unknown")
