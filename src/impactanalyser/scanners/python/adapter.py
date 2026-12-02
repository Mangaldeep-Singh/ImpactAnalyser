"""Static observations from a scoped subset of Python and SQLAlchemy."""

import ast
import re
from pathlib import Path
from urllib.parse import urlsplit

from impactanalyser.core.identifiers import api_operation_id, python_symbol_id
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations
from impactanalyser.scanners.python.scanner import definitions, module_name

_SQL = re.compile(r"\s*(SELECT|INSERT|UPDATE|DELETE|WITH|CREATE|ALTER|DROP)\b", re.I)
_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def _string(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}"
    return ""


def _assignment(node: ast.stmt) -> tuple[str, ast.expr | None]:
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        return _name(node.targets[0]), node.value
    if isinstance(node, ast.AnnAssign):
        return _name(node.target), node.value
    return "", None


def analyze_python(source: str, path: Path, root: Path | None = None) -> AdapterResult:
    out = Observations("python", path.as_posix(), source)
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError) as exc:
        line = (exc.lineno if isinstance(exc, SyntaxError) else None) or 1
        out.unknown(line, "python.syntax", "Python could not be parsed")
        return out.result()
    module = module_name(path, root)
    owner = out.node(python_symbol_id(module, "<module>"), module, "module", 1, "python.module")
    scopes = {}
    for node in definitions(source, path, root):
        identity = out.node(
            node.id, node.name, node.node_type, node.source_line or 1, "python.definition"
        )
        out.link(owner, identity, "defines", node.source_line or 1, "python.definition")
        scopes[(node.source_line, node.name)] = identity
    for statement in tree.body:
        name, value = _assignment(statement)
        literal = _string(value)
        if name and literal is not None and (_SQL.match(literal) or name.upper().endswith("_SQL")):
            line = value.lineno if value is not None else statement.lineno
            out.reference(owner, literal, "sql_statement", line, "python.sql_constant")

    pending: list[tuple[ast.AST, str]] = [(tree, owner)]
    while pending:
        node_ast, scope = pending.pop()
        if isinstance(node_ast, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = scopes.get((node_ast.lineno, node_ast.name), scope)
        if isinstance(node_ast, ast.Import):
            for alias in node_ast.names:
                out.reference(scope, alias.name, "module", node_ast.lineno, "python.import")
        elif isinstance(node_ast, ast.ImportFrom):
            prefix = "." * node_ast.level + (node_ast.module or "")
            for alias in node_ast.names:
                separator = "." if node_ast.module else ""
                out.reference(
                    scope,
                    prefix + separator + alias.name,
                    "python_symbol",
                    node_ast.lineno,
                    "python.from_import",
                )
        elif isinstance(node_ast, ast.ClassDef):
            _mapping(node_ast, scope, out)
        elif isinstance(node_ast, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node_ast.decorator_list:
                if isinstance(decorator, ast.Call):
                    receiver, _, method = _name(decorator.func).rpartition(".")
                    route = _string(decorator.args[0]) if decorator.args else None
                    if receiver in {"app", "router"} and method in _METHODS:
                        if route and route.startswith("/"):
                            endpoint = out.node(
                                api_operation_id(method, route),
                                route,
                                "operation",
                                decorator.lineno,
                                "python.route",
                            )
                            out.link(
                                scope, endpoint, "declares_route", decorator.lineno, "python.route"
                            )
                        else:
                            out.unknown(decorator.lineno, "python.route_dynamic", "Dynamic route")
        elif isinstance(node_ast, ast.Call):
            _call(node_ast, scope, out)
        pending.extend((child, scope) for child in reversed(list(ast.iter_child_nodes(node_ast))))
    return out.result()


def _mapping(node: ast.ClassDef, owner: str, out: Observations) -> None:
    for statement in node.body:
        name, value = _assignment(statement)
        if name != "__tablename__":
            continue
        table = _string(value)
        if table is None:
            out.unknown(statement.lineno, "python.orm_table_dynamic", "Dynamic ORM table name")
            return
        table_id = out.node(
            f"{owner}.%3Ctable%3E",
            table,
            "orm_table",
            statement.lineno,
            "python.orm_table",
        )
        out.reference(table_id, table, "table", statement.lineno, "python.orm_table")
        out.link(owner, table_id, "maps_table", statement.lineno, "python.orm_table")
        for column in node.body:
            prop, call = _assignment(column)
            if not prop or not isinstance(call, ast.Call):
                continue
            if _name(call.func).rsplit(".", 1)[-1] not in {"Column", "mapped_column"}:
                continue
            column_name = (_string(call.args[0]) if call.args else None) or prop
            column_id = out.node(
                f"{owner}.%3Ccolumn%3E.{prop}",
                column_name,
                "orm_column",
                column.lineno,
                "python.orm_column",
            )
            out.link(table_id, column_id, "contains", column.lineno, "python.orm_column")
            out.reference(
                column_id, f"{table}.{column_name}", "column", column.lineno, "python.orm_column"
            )
            for arg in call.args:
                if isinstance(arg, ast.Call) and _name(arg.func).rsplit(".", 1)[-1] == "ForeignKey":
                    target = _string(arg.args[0]) if arg.args else None
                    if target is not None:
                        out.reference(column_id, target, "column", arg.lineno, "python.foreign_key")
                    else:
                        out.unknown(arg.lineno, "python.foreign_key_dynamic", "Dynamic foreign key")
        return


def _call(call: ast.Call, owner: str, out: Observations) -> None:
    name = _name(call.func)
    receiver, _, method = name.rpartition(".")
    arg = call.args[0] if call.args else None
    if name in {"text", "sqlalchemy.text"} or method in {"execute", "executemany"}:
        if isinstance(arg, ast.Call) and _name(arg.func) in {"text", "sqlalchemy.text"}:
            return  # The inner text call reports the query.
        sql = _string(arg)
        if sql is None and isinstance(arg, ast.Name):
            # Module constants are observations, not proven bindings at a call site.
            out.unknown(call.lineno, "python.sql_name", "SQL name binding is unresolved")
        elif sql is None:
            out.unknown(call.lineno, "python.sql_dynamic", "SQL expression is not a string literal")
        else:
            out.reference(
                owner,
                sql,
                "sql_statement",
                arg.lineno if arg else call.lineno,
                "python.embedded_sql",
            )
    elif receiver in {"requests", "httpx", "client"} and method in _METHODS:
        target = _string(arg)
        try:
            url = urlsplit(target) if target else None
        except ValueError:
            url = None
        if url and (
            (not url.scheme and not url.netloc and url.path.startswith("/"))
            or (url.scheme in {"http", "https"} and url.netloc)
        ):
            out.reference(
                owner,
                api_operation_id(method, url.path or "/"),
                "operation",
                call.lineno,
                "python.http_call",
                qualifier=url.netloc or None,
            )
        else:
            out.unknown(call.lineno, "python.http_dynamic", "HTTP target not resolved")
