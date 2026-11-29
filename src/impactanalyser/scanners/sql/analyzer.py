"""SQL dialect parsing helpers. This is not a complete PL/SQL parser."""

import sqlglot
from sqlglot.errors import ParseError


SUPPORTED_DIALECTS = {"postgres", "sqlite", "oracle"}


def parse_sql_statements(sql: str, dialect: str) -> list[str]:
    normalized = dialect.lower()
    if normalized not in SUPPORTED_DIALECTS:
        raise ValueError(f"Unsupported SQL dialect: {dialect}")
    try:
        expressions = sqlglot.parse(sql, read=normalized)
    except ParseError:
        raise
    return [expression.sql(dialect=normalized) for expression in expressions if expression]
