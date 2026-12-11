"""Shared SQLGlot source mechanics, without adapter policy."""

import re
from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokens import TokenType

SQL_DIALECTS = ("postgres", "oracle", "mysql", "tsql")
_MYSQL_DYNAMIC = re.compile(r"^\s*(?:PREPARE|EXECUTE|DEALLOCATE\s+PREPARE)\b", re.I)
_TSQL_DYNAMIC = re.compile(
    r"^\s*EXEC(?:UTE)?\s*(?:\(|@|(?:\w+\.)?(?:\[sp_executesql\]|sp_executesql)\b)",
    re.I,
)
_MYSQL_ROUTINE = re.compile(r"(?mi)^\s*(?:DELIMITER\b|CREATE\s+(?:PROCEDURE|FUNCTION|TRIGGER)\b)")
_TSQL_ROUTINE = re.compile(
    r"(?mi)^[ \t]*(?:CREATE(?:\s+OR\s+ALTER)?|ALTER)\s+(?:PROC(?:EDURE)?|FUNCTION|TRIGGER)\b"
)
_GO = re.compile(r"\s*GO(?:\s+[1-9]\d*)?\s*(?:--[^\n]*)?", re.I)
_NEW_SQL_ID = r"(?:\[(?:[^\]]|\]\])+\]|\x60(?:[^\x60]|\x60\x60)+\x60|[A-Za-z_][\w$#]*)"
_COLUMN_CHANGE = re.compile(
    rf"ALTER\s+TABLE\s+(?P<table>{_NEW_SQL_ID}(?:\s*\.\s*{_NEW_SQL_ID})?)\s+"
    rf"(?P<verb>MODIFY|ALTER|CHANGE)\s+(?:COLUMN\s+)?(?P<column>{_NEW_SQL_ID})\s+(?P<type>.+)",
    re.I | re.S,
)
_RENAME_TARGET = re.compile(rf"{_NEW_SQL_ID}\s*\.\s*{_NEW_SQL_ID}\s*\.\s*{_NEW_SQL_ID}")
_TSQL_DROP_COLUMNS = re.compile(
    rf"(ALTER\s+TABLE\s+{_NEW_SQL_ID}(?:\s*\.\s*{_NEW_SQL_ID})?)\s+DROP\s+COLUMN\s+"
    rf"({_NEW_SQL_ID}(?:\s*,\s*{_NEW_SQL_ID})+)",
    re.I | re.S,
)


def _native_alter(text: str, dialect: str) -> exp.Alter | None:
    if dialect == "tsql" and (multiple := _TSQL_DROP_COLUMNS.fullmatch(text.strip())):
        drops: list[exp.Expression] = []
        table = None
        for match in re.finditer(_NEW_SQL_ID, multiple[2]):
            drop = sqlglot.parse_one(f"{multiple[1]} DROP COLUMN {match[0]}", read=dialect)
            if not isinstance(drop, exp.Alter) or len(drop.args.get("actions", ())) != 1:
                return None
            table = drop.this
            action = drop.args["actions"][0]
            action.this.meta["line"] = 1 + text[: multiple.start(2) + match.start()].count("\n")
            drops.append(action)
        return exp.Alter(this=table, kind="TABLE", actions=drops)
    matched = _COLUMN_CHANGE.fullmatch(text.strip())
    if not matched:
        return None
    verb = matched["verb"].upper()
    if (dialect == "tsql" and verb != "ALTER") or (
        dialect == "mysql" and verb not in {"MODIFY", "CHANGE"}
    ):
        return None
    declaration = (
        matched["type"] if verb == "CHANGE" else (f"{matched['column']} {matched['type']}")
    )
    parsed = sqlglot.parse_one(f"CREATE TABLE {matched['table']} ({declaration})", read=dialect)
    if not isinstance(parsed, exp.Create) or not isinstance(parsed.this, exp.Schema):
        return None
    schema = parsed.this
    if len(schema.expressions) != 1 or not isinstance(schema.expressions[0], exp.ColumnDef):
        return None
    column = schema.expressions[0]
    old = sqlglot.parse_one(f"SELECT {matched['column']}", read=dialect).expressions[0]
    actions: list[exp.Expression] = []
    if verb == "CHANGE" and column.this != old.this:
        actions.append(exp.RenameColumn(this=old, to=exp.Column(this=column.this.copy())))
    else:
        action = exp.AlterColumn(this=old, dtype=column.args.get("kind"))
        nullability = [
            constraint.kind.args.get("allow_null", False)
            for constraint in column.constraints
            if isinstance(constraint.kind, exp.NotNullColumnConstraint)
        ]
        if nullability:
            action.set("allow_null", nullability[0])
        actions.append(action)
    for action in actions:
        action.meta["line"] = 1 + text[: matched.start("column")].count("\n")
        action.this.meta["line"] = action.meta["line"]
    return exp.Alter(this=schema.this, kind="TABLE", actions=actions)


def _tsql_rename(statement: exp.Expression) -> exp.Alter | None:
    if not isinstance(statement, exp.Execute) or not isinstance(statement.this, exp.Table):
        return None
    proc = statement.this
    args = statement.expressions
    if (
        proc.name.casefold() != "sp_rename"
        or proc.db.casefold() not in {"", "sys"}
        or proc.catalog
        or len(args) != 3
        or not all(
            isinstance(arg, exp.National) or isinstance(arg, exp.Literal) and arg.is_string
            for arg in args
        )
    ):
        return None
    target, new, kind = (arg.name for arg in args)
    if kind.upper() != "COLUMN" or not _RENAME_TARGET.fullmatch(target):
        return None
    if not re.fullmatch(_NEW_SQL_ID, new):
        return None
    source = sqlglot.parse_one(f"SELECT {target}", read="tsql").expressions[0]
    replacement = sqlglot.parse_one(f"SELECT {new}", read="tsql").expressions[0]
    if not isinstance(source, exp.Column) or not isinstance(replacement, exp.Column):
        return None
    table = exp.Table(this=source.args["table"].copy(), db=source.args["db"].copy())
    action = exp.RenameColumn(this=exp.Column(this=source.this.copy()), to=replacement)
    return exp.Alter(this=table, kind="TABLE", actions=[action])


def polyglot_boundary(
    dialect: str,
    source: str,
    statement: exp.Expression | None,
) -> tuple[str, str] | None:
    """Reject dynamic SQL and remote identities before emitting local links."""
    if dialect == "mysql" and _MYSQL_DYNAMIC.match(source):
        return "mysql.dynamic_sql", "Prepared SQL requires runtime statement resolution"
    if dialect == "tsql":
        if _TSQL_DYNAMIC.match(source) or (
            isinstance(statement, exp.Execute)
            and str(statement.this.name).casefold() == "sp_executesql"
        ):
            return "tsql.dynamic_sql", "Executed SQL requires runtime statement resolution"
        if statement is not None and (
            any(table.catalog for table in statement.find_all(exp.Table))
            or any(
                call.name.upper() in {"OPENQUERY", "OPENROWSET", "OPENDATASOURCE"}
                for call in statement.find_all(exp.Anonymous)
            )
        ):
            return "tsql.remote_relation", "Cross-database or linked-server identity is unresolved"
    return None


def sql_statements(
    source: str,
    dialect: str,
) -> Iterator[tuple[int, str, exp.Expression | None]]:
    if dialect == "mysql" and (routine := _MYSQL_ROUTINE.search(source)):
        yield source.count("\n", 0, routine.start()) + 1, source, None
        return
    try:
        tokens = sqlglot.tokenize(source, read=dialect)
    except TokenError:
        yield 1, source, None
        return
    start = None
    skip_through = -1
    routine_start = _TSQL_ROUTINE.search(source) if dialect == "tsql" else None
    for token in tokens:
        if token.start <= skip_through:
            continue
        if dialect == "tsql" and token.text.upper() == "GO":
            line_start = source.rfind("\n", 0, token.start) + 1
            line_end = source.find("\n", token.end + 1)
            if line_end < 0:
                line_end = len(source)
            if _GO.fullmatch(source[line_start:line_end]):
                if start is not None:
                    yield _parse(source, start, line_start, dialect)
                start = None
                skip_through = line_end
                continue
        if routine_start and token.start >= routine_start.start():
            if start is not None and start < routine_start.start():
                yield _parse(source, start, routine_start.start(), dialect)
            at = source.count("\n", 0, routine_start.start()) + 1
            yield at, source[routine_start.start() :], None
            return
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
    if polyglot_boundary(dialect, text, None):
        return line, text, None
    try:
        native = _native_alter(text, dialect) if dialect in {"mysql", "tsql"} else None
        stmt = native or sqlglot.parse_one(text, read=dialect)
        if dialect == "tsql":
            stmt = _tsql_rename(stmt) or stmt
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
