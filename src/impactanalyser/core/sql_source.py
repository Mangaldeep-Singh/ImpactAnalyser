"""Shared SQLGlot source mechanics, without adapter policy."""

from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokens import TokenType


def sql_statements(
    source: str,
    dialect: str,
) -> Iterator[tuple[int, str, exp.Expression | None]]:
    try:
        tokens = sqlglot.tokenize(source, read=dialect)
    except TokenError:
        yield 1, source, None
        return
    start = None
    for token in tokens:
        if token.token_type == TokenType.SEMICOLON:
            if start is not None:
                yield _parse(source, start, token.start, dialect)
                start = None
        elif start is None:
            start = token.start
    if start is not None:
        yield _parse(source, start, len(source), dialect)


def _parse(
    source: str, start: int, end: int, dialect: str
) -> tuple[int, str, exp.Expression | None]:
    text = source[start:end]
    line = source.count("\n", 0, start) + 1
    try:
        stmt = sqlglot.parse_one(text, read=dialect)
    except (ParseError, TokenError, RecursionError):
        stmt = None
    return line, text, stmt


def line_at(node: exp.Expression, start: int) -> int:
    identifier = node.this
    if isinstance(identifier, exp.Expression):
        node = identifier
    return start + int(node.meta.get("line", 1)) - 1


def identifier(node: object) -> tuple[str, bool]:
    if isinstance(node, exp.Identifier):
        return node.name, bool(node.args.get("quoted"))
    return "", False


def relation(node: exp.Table) -> tuple[str, bool, str, bool]:
    schema, schema_quoted = identifier(node.args.get("db"))
    table, table_quoted = identifier(node.this)
    return schema, schema_quoted, table, table_quoted
