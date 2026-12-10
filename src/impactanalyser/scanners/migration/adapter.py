"""Migration operation observations from Alembic, Flyway and Liquibase."""

import ast
import re
from pathlib import PurePosixPath

import yaml
from sqlglot import exp

from impactanalyser.core.identifiers import (
    database_column_id,
    database_object_id,
    oracle_column_id,
)
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_access import DML, mutation
from impactanalyser.core.sql_source import (
    SQL_DIALECTS,
    line_at,
    polyglot_boundary,
    relation,
    sql_statements,
)

_ALEMBIC = {
    "create_table",
    "drop_table",
    "rename_table",
    "add_column",
    "drop_column",
    "alter_column",
    "create_view",
    "drop_view",
    "alter_view",
    "rename_view",
}
_LIQUIBASE = {
    "createTable": "create_table",
    "dropTable": "drop_table",
    "renameTable": "rename_table",
    "addColumn": "add_column",
    "dropColumn": "drop_column",
    "renameColumn": "rename_column",
    "modifyDataType": "alter_column",
    "addNotNullConstraint": "alter_column",
    "dropNotNullConstraint": "alter_column",
    "createView": "create_view",
    "dropView": "drop_view",
    "renameView": "rename_view",
}


def _target_id(
    dialect: str,
    kind: str,
    schema: str,
    name: str,
    column: str = "",
    *,
    quoted: tuple[bool, bool, bool] = (False, False, False),
) -> str | None:
    if not schema or not name:
        return None
    if "column" in kind:
        if not column:
            return None
        return database_column_id(dialect, schema, name, column, quoted=quoted)
    return database_object_id(
        dialect,
        schema,
        name,
        object_type="view" if "view" in kind else "table",
        quoted=(quoted[0], quoted[1]),
    )


_SQL_ACTIONS = {
    exp.ColumnDef: "add_column",
    exp.AlterColumn: "alter_column",
    exp.RenameColumn: "rename_column",
    exp.AlterRename: "rename_table",
    exp.Drop: "drop_column",
}

_ORACLE_IDENTIFIER = r'"(?:[^"]|"")+"|[A-Za-z][A-Za-z0-9_$#]*'
_ORACLE_MODIFY = re.compile(
    rf"ALTER\s+TABLE\s+(?P<schema>{_ORACLE_IDENTIFIER})\s*\.\s*"
    rf"(?P<table>{_ORACLE_IDENTIFIER})\s+MODIFY\s*\((?P<columns>.+)\)",
    re.I | re.S,
)
_ORACLE_MODIFY_COLUMN = re.compile(
    rf"\s*(?P<column>{_ORACLE_IDENTIFIER})\s+"
    r"(?:(?:VARCHAR2|NVARCHAR2|NUMBER|CHAR|NCHAR|DATE|INTEGER)"
    r"(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*(?:BYTE|CHAR)?\s*\))?"
    r"(?:\s+(?:NOT\s+)?NULL)?|(?:NOT\s+)?NULL)\s*(?P<separator>,|$)",
    re.I,
)
_ORACLE_SYNONYM = re.compile(
    rf"CREATE\s+(?:OR\s+REPLACE\s+)?SYNONYM\s+(?:{_ORACLE_IDENTIFIER})\s*\.\s*"
    rf"(?:{_ORACLE_IDENTIFIER})\s+FOR\s+(?:{_ORACLE_IDENTIFIER})\s*\.\s*"
    rf"(?:{_ORACLE_IDENTIFIER})",
    re.I,
)


def analyze_migration(
    source: str,
    file: str,
    framework: str,
    dialect: str = "postgres",
    *,
    available_files: frozenset[str] = frozenset(),
) -> AdapterResult:
    out = Observations(f"migration.{framework}", file, source)
    owner = out.node(f"migration://{framework}/{file}", file, "migration", 1, "migration.file")
    if framework == "liquibase" and file.lower().endswith((".yaml", ".yml")):
        _liquibase(out, owner, dialect, available_files)
    elif dialect not in SQL_DIALECTS:
        out.unknown(1, "migration.dialect", "Unsupported SQL dialect")
    elif framework == "alembic":
        _alembic(out, owner, dialect)
    elif framework in {"flyway", "liquibase"} and file.lower().endswith(".sql"):
        phase = (
            "downgrade"
            if framework == "flyway" and re.match(r"U[0-9._]+__", file.rsplit("/", 1)[-1], re.I)
            else "forward"
        )
        _sql(out, owner, source, 1, dialect, phase=phase)
    else:
        out.unknown(1, "migration.format", "Unsupported migration format")
    return out.result()


def _record(
    out: Observations,
    owner: str,
    action: str,
    target: str,
    line: int,
    **details: object,
) -> None:
    if not target:
        out.unknown(line, "migration.target_unknown", "Cannot identify the migration target")
        return
    # An operation is an occurrence; a target identity belongs to its owning SQL dialect.
    identity = f"{owner}/operation/{len(out.edges) + 1}"
    op = out.node(
        identity,
        action,
        "migration_operation",
        line,
        "migration.operation",
        operation=action,
        target=target,
        **details,
    )
    out.link(owner, op, "contains", line, "migration.operation")
    out.reference(op, target, "migration_target", line, "migration.target")


def _literal(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _column_constructor(call: ast.Call) -> bool:
    return (
        isinstance(call.func, ast.Name)
        and call.func.id == "Column"
        or isinstance(call.func, ast.Attribute)
        and call.func.attr == "Column"
    )


def _alembic(out: Observations, owner: str, dialect: str) -> None:
    try:
        tree = ast.parse(out.source)
    except (SyntaxError, RecursionError, ValueError) as exc:
        line = (exc.lineno if isinstance(exc, SyntaxError) else None) or 1
        out.unknown(line, "migration.syntax", "Invalid Alembic revision")
        return
    direct_calls = {
        statement.value: function.name
        for function in tree.body
        if isinstance(function, ast.FunctionDef) and function.name in {"upgrade", "downgrade"}
        for statement in function.body
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
    }
    for node in sorted(
        (item for item in ast.walk(tree) if isinstance(item, ast.Call)),
        key=lambda call: (call.lineno, call.col_offset),
    ):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not isinstance(node.func.value, ast.Name) or node.func.value.id != "op":
            continue
        phase = direct_calls.get(node)
        if phase is None:
            out.unknown(
                node.lineno, "migration.alembic_control_flow", "Operation execution is uncertain"
            )
            continue
        name = node.func.attr
        first = node.args[0] if node.args else None
        if name == "execute":
            if sql := _literal(first):
                assert isinstance(first, ast.Constant)
                segment = ast.get_source_segment(out.source, first) or ""
                quote_start = re.match(r"""[rRuU]?(?:'''|\"\"\")""", segment)
                exact = quote_start is not None and segment[quote_start.end() : -3] == sql
                _sql(out, owner, sql, first.lineno, dialect, anchor=not exact, phase=phase)
            else:
                out.unknown(node.lineno, "migration.dynamic_sql", "Alembic execute is not literal")
        elif name in _ALEMBIC:
            details: dict[str, object] = {"phase": phase}
            second = node.args[1] if len(node.args) > 1 else None
            if name in {"create_table", "add_column"}:
                columns = node.args[1:] if name == "create_table" else node.args[1:2]
                details["columns"] = [
                    (_literal(arg.args[0]), arg.lineno)
                    for arg in columns
                    if isinstance(arg, ast.Call)
                    and arg.args
                    and _column_constructor(arg)
                    and _literal(arg.args[0])
                ]
                if name == "add_column" and isinstance(second, ast.Call):
                    details["nullable_addition"] = (
                        _column_constructor(second)
                        and all(
                            kw.arg == "nullable"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                            for kw in second.keywords
                        )
                        and len(second.args) == 2
                    )
            if name == "add_column" and isinstance(second, ast.Call) and second.args:
                if not _column_constructor(second):
                    out.unknown(
                        node.lineno, "migration.target_unknown", "Unrecognized column declaration"
                    )
                    continue
                details["column"] = _literal(second.args[0])
            elif name in {"drop_column", "alter_column"}:
                details["column"] = _literal(second)
            elif name in {"rename_table", "rename_view"}:
                details["new_name"] = _literal(second)
            for field in node.keywords:
                if field.arg in {"schema", "new_column_name"}:
                    details[field.arg] = _literal(field.value)
            if any(value == "" for value in details.values()):
                out.unknown(node.lineno, "migration.target_unknown", "Dynamic migration detail")
            col = str(details.get("column") or "")
            schema = str(details.get("schema") or "")
            target = _literal(first)
            details["target_id"] = (
                _target_id(dialect, name, schema, target, col)
                if all(
                    re.fullmatch(r"[a-z_][a-z0-9_]*", part)
                    for part in (schema, target, col)
                    if part
                )
                else None
            )
            if name == "alter_column" and "new_column_name" in details:
                name = "rename_column"
            if name in {"rename_column", "rename_table", "rename_view"}:
                replacement = str(details.get("new_column_name") or details.get("new_name") or "")
                if re.fullmatch(r"[a-z_][a-z0-9_]*", replacement):
                    details["replacement_id"] = (
                        _target_id(dialect, name, schema, target, replacement)
                        if name == "rename_column"
                        else _target_id(dialect, name, schema, replacement)
                    )
            _record(out, owner, name, target, node.lineno, **details)
        else:
            out.unknown(node.lineno, "migration.alembic_unsupported", "Unsupported Alembic op")


def _items(node: yaml.Node | None) -> dict[str, yaml.Node]:
    return (
        {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}
        if isinstance(node, yaml.MappingNode)
        else {}
    )


def _sequence(node: yaml.Node | None) -> list[yaml.Node]:
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _field(mapping: dict[str, yaml.Node], name: str) -> str:
    value = mapping.get(name)
    return value.value if isinstance(value, yaml.ScalarNode) else ""


def _liquibase(out: Observations, owner: str, dialect: str, available: frozenset[str]) -> None:
    try:
        root = yaml.compose(out.source, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError) as exc:
        line = getattr(getattr(exc, "problem_mark", None), "line", 0) + 1
        out.unknown(line, "migration.syntax", "Malformed Liquibase YAML")
        return
    changes = _items(root).get("databaseChangeLog")
    if not isinstance(changes, yaml.SequenceNode):
        out.unknown(1, "migration.liquibase_shape", "Expected databaseChangeLog sequence")
        return
    for item in changes.value:
        inclusion = _items(_items(item).get("include"))
        if inclusion:
            included = _field(inclusion, "file")
            path = PurePosixPath(included)
            if _field(inclusion, "relativeToChangelogFile").lower() == "true":
                path = PurePosixPath(out.file).parent / path
            if path.as_posix() in available and ".." not in path.parts:
                _record(out, owner, "include", path.as_posix(), item.start_mark.line + 1)
            else:
                out.unknown(
                    item.start_mark.line + 1,
                    "migration.include",
                    "Included changelog is unavailable in this snapshot",
                )
            continue
        change_set = _items(_items(item).get("changeSet"))
        dbms = _field(change_set, "dbms").strip().lower()
        selected = {
            "postgresql": "postgres",
            "oracle": "oracle",
            "mysql": "mysql",
            "mssql": "tsql",
            "sqlserver": "tsql",
            "tsql": "tsql",
        }.get(dbms)
        if (dbms and not selected) or (selected and dialect not in {"unknown", selected}):
            out.unknown(item.start_mark.line + 1, "migration.dialect", "Unresolved DBMS selection")
            continue
        effective = selected or dialect
        if effective not in SQL_DIALECTS:
            out.unknown(item.start_mark.line + 1, "migration.dialect", "Unspecified DBMS")
            continue
        steps = change_set.get("changes")
        if not isinstance(steps, yaml.SequenceNode):
            out.unknown(
                item.start_mark.line + 1,
                "migration.liquibase_shape",
                "External includes or unsupported change set",
            )
            continue
        for step in _sequence(steps):
            for name, payload in _items(step).items():
                line = payload.start_mark.line + 1
                fields = _items(payload)
                if name == "sql":
                    sql = _field(fields, "sql")
                    if sql:
                        _sql(out, owner, sql, line, effective, anchor=True)
                        continue
                if name in _LIQUIBASE:
                    target = next(
                        (
                            _field(fields, key)
                            for key in (
                                "tableName",
                                "oldTableName",
                                "viewName",
                                "oldViewName",
                            )
                            if _field(fields, key)
                        ),
                        "",
                    )
                    details = {
                        key: _field(fields, key)
                        for key in (
                            "schemaName",
                            "columnName",
                            "oldColumnName",
                            "newColumnName",
                            "newTableName",
                            "newViewName",
                            "newDataType",
                        )
                        if key in fields
                    }
                    columns = [
                        (_field(_items(column), "name"), column.start_mark.line + 1)
                        for entry in _sequence(fields.get("columns"))
                        if (column := _items(entry).get("column")) is not None
                    ]
                    operation = _LIQUIBASE[name]
                    if name == "createView" and _field(fields, "replaceIfExists").lower() == "true":
                        operation = "replace_view"
                    schema = details.get("schemaName", "")
                    old_column = details.get("oldColumnName", details.get("columnName", ""))
                    new_column = details.get("newColumnName", "")
                    renamed = details.get("newTableName", details.get("newViewName", ""))
                    _record(
                        out,
                        owner,
                        operation,
                        target,
                        line,
                        **details,
                        phase="forward",
                        target_id=_target_id(
                            effective,
                            operation,
                            schema,
                            target,
                            old_column,
                        ),
                        replacement_id=(
                            _target_id(effective, operation, schema, target, new_column)
                            if operation == "rename_column"
                            else _target_id(effective, operation, schema, renamed)
                        ),
                        columns=[c for c in columns if c[0]],
                    )
                else:
                    out.unknown(line, "migration.liquibase_unsupported", "Unsupported change")


def _record_write(
    out: Observations,
    owner: str,
    stmt: exp.Expression,
    dialect: str,
    at: int,
    anchor: bool,
) -> bool:
    write = mutation(stmt, dialect)
    if write is None or write.target.catalog or write.target.args.get("joins"):
        return False
    schema, _, table, _ = relation(write.target)
    if not schema or not table or "@" in write.target.sql(dialect=dialect):
        return False
    raw = ".".join(
        part.sql(dialect=dialect) for part in (write.target.args["db"], write.target.this)
    )
    metadata = {**write.access(), "dialect": dialect}
    out.reference(
        owner,
        raw,
        "table",
        at if anchor else line_at(write.target, at),
        "migration.dml",
        metadata=metadata,
    )
    for column in write.columns:
        part = column.this if isinstance(column, exp.Column) else column
        if isinstance(part, exp.Identifier):
            out.reference(
                owner,
                f"{raw}.{part.sql(dialect=dialect)}",
                "column",
                at if anchor else line_at(column, at),
                "migration.dml",
                metadata=metadata,
            )
    return True


def _sql(
    out: Observations,
    owner: str,
    source: str,
    offset: int,
    dialect: str,
    *,
    anchor: bool = False,
    phase: str = "forward",
) -> None:
    for line, statement, stmt in sql_statements(source, dialect):
        at = offset if anchor else offset + line - 1
        if boundary := polyglot_boundary(dialect, statement, stmt):
            out.unknown(at, *boundary)
            continue
        if isinstance(stmt, DML):
            if phase == "forward" and not _record_write(out, owner, stmt, dialect, at, anchor):
                out.unknown(at, "migration.write_target", "Mutation target is unresolved")
            continue
        if dialect == "oracle" and _ORACLE_SYNONYM.fullmatch(statement.strip()):
            _record(
                out,
                owner,
                "create_synonym",
                statement,
                at,
                phase=phase,
                declaration_sql=statement,
                declaration_anchored=anchor,
                dialect=dialect,
            )
            continue
        modify = _ORACLE_MODIFY.fullmatch(statement.strip()) if dialect == "oracle" else None
        if modify:
            columns = modify["columns"].strip()
            offset_in_columns = 0
            while field := _ORACLE_MODIFY_COLUMN.match(columns, offset_in_columns):
                parts = (modify["schema"], modify["table"], field["column"])
                quoted = tuple(part.startswith('"') for part in parts)
                schema, table, column = (
                    part[1:-1].replace('""', '"') if part.startswith('"') else part
                    for part in parts
                )
                _record(
                    out,
                    owner,
                    "alter_column",
                    table,
                    at
                    if anchor
                    else at
                    + statement[: modify.start("columns")].count("\n")
                    + modify["columns"][: field.start("column")].count("\n"),
                    phase=phase,
                    change_sql=field[0],
                    target_id=oracle_column_id(
                        schema, table, column, quoted=(quoted[0], quoted[1], quoted[2])
                    ),
                )
                offset_in_columns = field.end()
            if offset_in_columns != len(columns):
                out.unknown(
                    at, "migration.alter_unsupported", "Unsupported Oracle MODIFY operation"
                )
            continue
        if isinstance(stmt, (exp.Create, exp.Drop, exp.Alter)):
            target = stmt.this.this if isinstance(stmt.this, exp.Schema) else stmt.this
            kind = str(stmt.args.get("kind", "")).lower()
            if isinstance(target, exp.Table) and kind in {"table", "view"}:
                schema_id = target.args.get("db")
                schema_q = bool(schema_id and schema_id.args.get("quoted"))
                table_q = bool(target.this.args.get("quoted"))
                schema = "" if target.catalog else target.db
                if isinstance(stmt, exp.Alter):
                    for action in stmt.args.get("actions", []):
                        name = _SQL_ACTIONS.get(type(action))
                        if isinstance(action, exp.Drop) and action.args.get("kind") != "COLUMN":
                            name = None
                        action_line = at if anchor else line_at(action, at)
                        if name:
                            if kind == "view" and name == "rename_table":
                                name = "rename_view"
                            ident = action.this
                            if isinstance(ident, exp.Column):
                                ident = ident.this
                            column = ident.name if isinstance(ident, exp.Identifier) else ""
                            column_q = bool(
                                isinstance(ident, exp.Identifier) and ident.args.get("quoted")
                            )
                            renamed = (
                                action.args.get("to") if name == "rename_column" else action.this
                            )
                            if isinstance(renamed, exp.Column):
                                renamed = renamed.this
                            replacement, replacement_q = (
                                (renamed.name, bool(renamed.args.get("quoted")))
                                if isinstance(renamed, exp.Identifier)
                                else ("", False)
                            )
                            replacement_id = None
                            if replacement and name.startswith("rename_"):
                                replacement_id = _target_id(
                                    dialect,
                                    name,
                                    schema,
                                    target.name if name == "rename_column" else replacement,
                                    replacement if name == "rename_column" else "",
                                    quoted=(
                                        schema_q,
                                        table_q if name == "rename_column" else replacement_q,
                                        replacement_q,
                                    ),
                                )
                            _record(
                                out,
                                owner,
                                name,
                                target.sql(dialect=dialect),
                                action_line,
                                change_sql=statement
                                if dialect in {"mysql", "tsql"}
                                else action.sql(dialect=dialect),
                                new_name=(
                                    action.args["to"].name
                                    if isinstance(action, exp.RenameColumn)
                                    and isinstance(action.args.get("to"), exp.Expression)
                                    else action.this.name
                                    if isinstance(action, exp.AlterRename)
                                    else ""
                                ),
                                phase=phase,
                                replacement_id=replacement_id,
                                target_id=_target_id(
                                    dialect,
                                    name,
                                    schema,
                                    target.name,
                                    column,
                                    quoted=(schema_q, table_q, column_q),
                                ),
                            )
                        else:
                            out.unknown(
                                action_line,
                                "migration.alter_unsupported",
                                "Unsupported ALTER operation",
                            )
                else:
                    action = stmt.key
                    if action == "create" and stmt.args.get("replace"):
                        action = "replace"
                    _record(
                        out,
                        owner,
                        f"{action}_{kind}",
                        target.sql(dialect=dialect),
                        at,
                        phase=phase,
                        declaration_sql=statement if action in {"create", "replace"} else "",
                        declaration_anchored=anchor,
                        dialect=dialect,
                        target_id=_target_id(
                            dialect,
                            f"{action}_{kind}",
                            schema,
                            target.name,
                            quoted=(schema_q, table_q, False),
                        ),
                    )
                continue
        out.unknown(at, "migration.sql_unsupported", "SQL is malformed or outside supported DDL")
    if re.search(r"^\s*--\s*rollback\b", source, re.M | re.I):
        out.unknown(offset, "migration.rollback", "Commented rollback SQL is not analyzed")
