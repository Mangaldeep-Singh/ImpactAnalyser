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
_MYSQL = re.compile(
    r"\b(?:AUTO_INCREMENT|MODIFY\s+COLUMN|ENGINE\s*=\s*InnoDB)\b"
    r"|\bPREPARE\s+\w+\s+FROM\s+@",
    re.I,
)
_TSQL = re.compile(
    r"\b(?:IDENTITY\s*\(|EXEC(?:UTE)?[ \t]+(?:\w+\.)?sp_executesql\b|EXEC\s*\(@)"
    r"|^[ \t]*GO(?:[ \t]+\d+)?[ \t]*(?:--.*)?$",
    re.I | re.M,
)
_TSQL_IDENTIFIER = r"(?:[A-Za-z_][\w$]*|\[(?:[^\]\n]|\]\])+\])"
_TSQL_QUALIFIED = re.compile(
    rf"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+"
    rf"{_TSQL_IDENTIFIER}(?:\s*\.\s*{_TSQL_IDENTIFIER}){{3}}(?![\w$])",
    re.I,
)
_TSQL_BRACKET = re.compile(
    r"(?:\b(?:SELECT|AS|FROM|JOIN|INTO|UPDATE|TABLE)\s+|[.,]\s*)"
    r"\[[A-Za-z_][^\]\n]*\]",
    re.I,
)
_LABELS = {
    "postgresql": "postgres",
    "postgres": "postgres",
    "oracle": "oracle",
    "mysql": "mysql",
    "tsql": "tsql",
    "sqlserver": "tsql",
    "mssql": "tsql",
}
_URL = re.compile(
    r"^\s*sqlalchemy\.url\s*=\s*(postgresql|oracle|mysql|mssql)(?=[:+])",
    re.I | re.M,
)
_DBMS = re.compile(
    r"^\s*--\s*changeset\b[^\n]*\bdbms:(postgresql|oracle|mysql|mssql|sqlserver|tsql)\b",
    re.I | re.M,
)


def _sql_markers(source: str) -> set[str]:
    masked = _mask(source, quotes=True)
    markers = set()
    backtick_name = re.search(r"\b(?:FROM|JOIN|INTO|TABLE|UPDATE)\s+\x60", masked, re.I)
    if _MYSQL.search(masked) or backtick_name:
        markers.add("mysql")
    if _TSQL.search(masked) or _TSQL_BRACKET.search(masked) or _TSQL_QUALIFIED.search(masked):
        markers.add("tsql")
    if not markers and re.search(r"\bNVARCHAR\s*\(", masked, re.I):
        markers.add("tsql")
    if not markers:
        if _ORACLE.search(masked):
            markers.add("oracle")
        if _POSTGRES.search(masked):
            markers.add("postgres")
    return markers


def source_dialect(name: str, source: str, sources: dict[str, str], framework: str | None) -> str:
    path = PurePosixPath(name)
    explicit = {_LABELS[p.lower()] for p in path.parts[:-1] if p.lower() in _LABELS}
    markers = set(explicit)
    if path.suffix.lower() == ".sql":
        masked = _mask(source, quotes=True)
        declared = {_LABELS[match[1].lower()] for match in _DBMS.finditer(source)}
        inferred = declared or _sql_markers(source)
        if inferred == {"postgres"} and explicit.intersection({"mysql", "tsql"}):
            if not re.search(r"\b(?:TIMESTAMPTZ|JSONB)\b", masked, re.I):
                inferred = set()  # CREATE SCHEMA alone is common to the three dialects.
        markers.update(inferred)
    if framework == "alembic":
        for parent in path.parents:
            config = sources.get((parent / "alembic.ini").as_posix())
            if config is not None:
                markers.update(_LABELS[value.lower()] for value in _URL.findall(config))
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
    if (
        not markers.intersection({"mysql", "tsql"})
        and ancestor.parts
        and any(
            candidate.is_relative_to(ancestor)
            and candidate.suffix.lower() in {".pks", ".pkb", ".pls"}
            for candidate in map(PurePosixPath, sources)
        )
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
        if framework in {"liquibase", "flyway"}:
            for other, content in sources.items():
                candidate = PurePosixPath(other)
                if candidate.parent != path.parent or candidate.suffix.lower() != ".sql":
                    continue
                sibling = _sql_markers(content)
                markers.update(sibling if framework == "liquibase" else sibling & {"mysql", "tsql"})
    if len(markers) > 1:
        return "conflict"
    return next(iter(markers), "unknown")
