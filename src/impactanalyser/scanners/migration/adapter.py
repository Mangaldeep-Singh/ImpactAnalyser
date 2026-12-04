"""Migration operation observations from Alembic, Flyway and Liquibase."""

import ast
import re

import yaml
from sqlglot import exp

from impactanalyser.core.identifiers import (
    oracle_column_id,
    oracle_object_id,
    postgres_column_id,
    postgres_object_id,
)
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_source import line_at, sql_statements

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
        make_column = oracle_column_id if dialect == "oracle" else postgres_column_id
        return make_column(schema, name, column, quoted=quoted)
    make_object = oracle_object_id if dialect == "oracle" else postgres_object_id
    return make_object(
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
    rf"(?P<table>{_ORACLE_IDENTIFIER})\s+MODIFY\s*\(\s*"
    rf"(?P<column>{_ORACLE_IDENTIFIER})\s+"
    r"(?:(?:VARCHAR2|NVARCHAR2|NUMBER|CHAR|NCHAR|DATE|INTEGER)"
    r"(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*(?:BYTE|CHAR)?\s*\))?"
    r"(?:\s+(?:NOT\s+)?NULL)?|(?:NOT\s+)?NULL)\s*\)",
    re.I,
)


def analyze_migration(
    source: str,
    file: str,
    framework: str,
    dialect: str = "postgres",
) -> AdapterResult:
    out = Observations(f"migration.{framework}", file, source)
    owner = out.node(f"migration://{framework}/{file}", file, "migration", 1, "migration.file")
    if framework == "liquibase" and file.lower().endswith((".yaml", ".yml")):
        _liquibase(out, owner, dialect)
    elif dialect not in {"postgres", "oracle"}:
        out.unknown(1, "migration.dialect", "Unsupported SQL dialect")
    elif framework == "alembic":
        _alembic(out, owner, dialect)
    elif framework in {"flyway", "liquibase"} and file.lower().endswith(".sql"):
        _sql(out, owner, source, 1, dialect)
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


def _alembic(out: Observations, owner: str, dialect: str) -> None:
    try:
        tree = ast.parse(out.source)
    except (SyntaxError, RecursionError, ValueError) as exc:
        line = (exc.lineno if isinstance(exc, SyntaxError) else None) or 1
        out.unknown(line, "migration.syntax", "Invalid Alembic revision")
        return
    pending: list[tuple[ast.AST, str]] = [(tree, "unknown")]
    while pending:
        node, phase = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
            "upgrade",
            "downgrade",
        }:
            phase = node.name
        pending.extend((child, phase) for child in reversed(list(ast.iter_child_nodes(node))))
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not isinstance(node.func.value, ast.Name) or node.func.value.id != "op":
            continue
        name = node.func.attr
        first = node.args[0] if node.args else None
        if name == "execute":
            if sql := _literal(first):
                _sql(out, owner, sql, node.lineno, dialect, anchor=True, phase=phase)
            else:
                out.unknown(node.lineno, "migration.dynamic_sql", "Alembic execute is not literal")
        elif name in _ALEMBIC:
            details: dict[str, object] = {"phase": phase}
            second = node.args[1] if len(node.args) > 1 else None
            if name == "add_column" and isinstance(second, ast.Call) and second.args:
                details["column"] = _literal(second.args[0])
            elif name in {"drop_column", "alter_column"}:
                details["column"] = _literal(second)
            elif name in {"rename_table", "rename_view"}:
                details["new_name"] = _literal(second)
            for field in node.keywords:
                if field.arg in {"schema", "new_column_name"}:
                    details[field.arg] = _literal(field.value)
            if any(not value for value in details.values()):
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


def _liquibase(out: Observations, owner: str, dialect: str) -> None:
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
        change_set = _items(_items(item).get("changeSet"))
        dbms = _field(change_set, "dbms").strip().lower()
        selected = {"postgresql": "postgres", "oracle": "oracle"}.get(dbms)
        if (dbms and not selected) or (selected and dialect not in {"unknown", selected}):
            out.unknown(item.start_mark.line + 1, "migration.dialect", "Unresolved DBMS selection")
            continue
        effective = selected or dialect
        if effective not in {"postgres", "oracle"}:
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
                        _field(_items(_items(entry).get("column")), "name")
                        for entry in _sequence(fields.get("columns"))
                    ]
                    operation = _LIQUIBASE[name]
                    if name == "createView" and _field(fields, "replaceIfExists").lower() == "true":
                        operation = "replace_view"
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
                            details.get("schemaName", ""),
                            target,
                            details.get("oldColumnName", details.get("columnName", "")),
                        ),
                        columns=[c for c in columns if c],
                    )
                else:
                    out.unknown(line, "migration.liquibase_unsupported", "Unsupported change")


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
        modify = _ORACLE_MODIFY.fullmatch(statement.strip()) if dialect == "oracle" else None
        if modify:
            parts = modify.group("schema", "table", "column")
            quoted = tuple(part.startswith('"') for part in parts)
            schema, table, column = (
                part[1:-1].replace('""', '"') if part.startswith('"') else part for part in parts
            )
            _record(
                out,
                owner,
                "alter_column",
                table,
                at,
                phase=phase,
                change_sql=statement,
                target_id=oracle_column_id(
                    schema, table, column, quoted=(quoted[0], quoted[1], quoted[2])
                ),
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
                            _record(
                                out,
                                owner,
                                name,
                                target.sql(dialect=dialect),
                                action_line,
                                change_sql=action.sql(dialect=dialect),
                                phase=phase,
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
