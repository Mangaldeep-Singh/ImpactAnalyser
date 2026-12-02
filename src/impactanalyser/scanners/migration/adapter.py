"""Migration operation observations from Alembic, Flyway and Liquibase."""

import ast
import re

import yaml
from sqlglot import exp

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
    "createView": "create_view",
    "dropView": "drop_view",
    "renameView": "rename_view",
}
_SQL_ACTIONS = {
    exp.ColumnDef: "add_column",
    exp.AlterColumn: "alter_column",
    exp.RenameColumn: "rename_column",
    exp.AlterRename: "rename_table",
    exp.Drop: "drop_column",
}


def analyze_migration(
    source: str,
    file: str,
    framework: str,
    dialect: str = "postgres",
) -> AdapterResult:
    out = Observations(f"migration.{framework}", file, source)
    owner = out.node(f"migration://{framework}/{file}", file, "migration", 1, "migration.file")
    if dialect not in {"postgres", "oracle"}:
        out.unknown(1, "migration.dialect", "Unsupported SQL dialect")
    elif framework == "alembic":
        _alembic(out, owner, dialect)
    elif framework == "liquibase" and file.lower().endswith((".yaml", ".yml")):
        _liquibase(out, owner, dialect)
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
            _record(out, owner, name, _literal(first), node.lineno, **details)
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
                        _sql(out, owner, sql, line, dialect, anchor=True)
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
                    _record(
                        out,
                        owner,
                        _LIQUIBASE[name],
                        target,
                        line,
                        **details,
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
    for line, _, stmt in sql_statements(source, dialect):
        at = offset if anchor else offset + line - 1
        if isinstance(stmt, (exp.Create, exp.Drop, exp.Alter)):
            target = stmt.this.this if isinstance(stmt.this, exp.Schema) else stmt.this
            kind = str(stmt.args.get("kind", "")).lower()
            if isinstance(target, exp.Table) and kind in {"table", "view"}:
                if isinstance(stmt, exp.Alter):
                    for action in stmt.args.get("actions", []):
                        name = _SQL_ACTIONS.get(type(action))
                        if isinstance(action, exp.Drop) and action.args.get("kind") != "COLUMN":
                            name = None
                        action_line = at if anchor else line_at(action, at)
                        if name:
                            if kind == "view" and name == "rename_table":
                                name = "rename_view"
                            _record(
                                out,
                                owner,
                                name,
                                target.sql(dialect=dialect),
                                action_line,
                                change_sql=action.sql(dialect=dialect),
                                phase=phase,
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
                    )
                continue
        out.unknown(at, "migration.sql_unsupported", "SQL is malformed or outside supported DDL")
    if re.search(r"^\s*--\s*rollback\b", source, re.M | re.I):
        out.unknown(offset, "migration.rollback", "Commented rollback SQL is not analyzed")
