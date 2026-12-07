"""Static observations from a scoped subset of Python and SQLAlchemy."""

import ast
import re
from pathlib import Path
from urllib.parse import urlsplit

from impactanalyser.core.identifiers import api_operation_id, python_symbol_id
from impactanalyser.core.models import AdapterResult, Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.scanners.ml.pipeline import ml_aliases, observe_pipeline, sql_load
from impactanalyser.scanners.python.calls import observe_calls
from impactanalyser.scanners.python.orm_access import orm_access, orm_names
from impactanalyser.scanners.python.scanner import definitions, module_name

_SQL = re.compile(r"\s*(SELECT|INSERT|UPDATE|DELETE|MERGE|WITH|CREATE|ALTER|DROP)\b", re.I)
_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
_ORACLE_NAME = r'(?:"(?:[^"]|"")+"|[A-Za-z][\w$#]*)'
_ORACLE_TARGET = rf"{_ORACLE_NAME}(?:\s*\.\s*{_ORACLE_NAME}){{1,2}}"
_ORACLE_BLOCK = re.compile(
    rf"\s*BEGIN\s+({_ORACLE_TARGET})\s*(?:\((?:[^();']|'(?:[^']|'')*')*\))?\s*;\s*END\s*;\s*",
    re.I,
)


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


def _scope_nodes(scope: ast.AST) -> list[ast.AST]:
    pending = list(ast.iter_child_nodes(scope))
    result = []
    while pending:
        node = pending.pop()
        result.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))
    return result


def _bindings(
    scope: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[dict[str, ast.expr], dict[str, int]]:
    counts: dict[str, int] = {}

    def record(name: str) -> None:
        counts[name] = counts.get(name, 0) + 1

    for node in _scope_nodes(scope):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            record(node.id)
        elif isinstance(node, ast.arg):
            record(node.arg)
        elif isinstance(node, ast.alias):
            record(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            record(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                record(name)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchStar, ast.MatchAs)) and node.name:
            record(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            record(node.rest)
    bindings = {
        name: value
        for stmt in scope.body
        for name, value in [_assignment(stmt)]
        if value is not None and (_string(value) is not None or isinstance(value, ast.Call))
        and counts.get(name) == 1
    }
    return bindings, counts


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
    global_bindings, global_names = _bindings(tree)
    pipeline_aliases = ml_aliases(tree.body, global_names)
    observe_calls(tree, out, module, owner, scopes)
    orm_selects = {"sqlalchemy.select"}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "sqlalchemy" and not stmt.level:
            orm_selects.update(
                alias.asname or alias.name for alias in stmt.names if alias.name == "select"
            )
        elif isinstance(stmt, ast.Import):
            orm_selects.update(
                f"{alias.asname}.select"
                for alias in stmt.names
                if alias.name == "sqlalchemy" and alias.asname
            )
    nonlocal_names = set()
    for scope_node in ast.walk(tree):
        if isinstance(scope_node, ast.Global):
            for name in scope_node.names:
                global_bindings.pop(name, None)
        if isinstance(scope_node, ast.Nonlocal):
            nonlocal_names.update(scope_node.names)
    for name, value in global_bindings.items():
        literal = _string(value)
        if literal is not None and (_SQL.match(literal) or name.upper().endswith("_SQL")):
            _sql_reference(owner, literal, value, "python.sql_constant", out)

    names = orm_names(tree, _scope_nodes(tree), module, path.name == "__init__.py")
    pending: list[tuple[ast.AST, str, dict[str, ast.expr], dict[str, str], dict[str, str]]] = [
        (tree, owner, global_bindings, names, pipeline_aliases)
    ]
    wrapped_sql: set[int] = set()
    while pending:
        node_ast, scope, bindings, names, pipeline_aliases = pending.pop()
        outer_bindings = bindings
        outer_names = names
        outer_pipeline_aliases = pipeline_aliases
        if isinstance(node_ast, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = scopes.get((node_ast.lineno, node_ast.name), scope)
        if isinstance(node_ast, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            local, shadowed = _bindings(node_ast)
            bindings = {k: v for k, v in bindings.items() if k not in shadowed}
            names = {k: v for k, v in names.items() if k not in shadowed}
            pipeline_aliases = {
                name: target for name, target in pipeline_aliases.items() if name not in shadowed
            }
            pipeline_aliases.update(ml_aliases(node_ast.body, shadowed))
            bindings.update((k, v) for k, v in local.items() if k not in nonlocal_names)
        elif isinstance(node_ast, ast.Lambda):
            bindings = {}
            names = {}
            pipeline_aliases = {}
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
            if (
                _name(node_ast.func).rsplit(".", 1)[-1] in {"execute", "executemany"}
                and node_ast.args and isinstance(nested := node_ast.args[0], ast.Call)
                and _name(nested.func) in {"text", "sqlalchemy.text"}
            ):
                wrapped_sql.add(id(nested))
            if id(node_ast) not in wrapped_sql and not orm_access(
                node_ast, scope, out, bindings, names
            ):
                _call(node_ast, scope, out, bindings, orm_selects, pipeline_aliases)
        observe_pipeline(node_ast, scope, out, pipeline_aliases, module, bindings)
        pending.extend(
            (
                child,
                scope,
                outer_bindings
                if isinstance(node_ast, ast.ClassDef)
                and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else bindings,
                outer_names
                if isinstance(node_ast, ast.ClassDef)
                and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else names,
                outer_pipeline_aliases
                if isinstance(node_ast, ast.ClassDef)
                and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else pipeline_aliases,
            )
            for child in reversed(list(ast.iter_child_nodes(node_ast)))
        )
    ml_scopes = {
        ref.source_id for ref in out.references if ref.evidence[0].rule_id.startswith("ml.")
    }
    for identity in ml_scopes | {key for key in out.nodes if key.startswith("ml://")}:
        out.nodes[identity].metadata["layer"] = "ml"
    for edge in list(out.edges):
        if edge.relationship == "declares_route" and edge.source_id in ml_scopes:
            out.link(
                edge.target_id, edge.source_id, "implemented_by",
                edge.evidence[0].line or 1, "ml.serving_implementation",
            )
    return out.result()


def _mapping(node: ast.ClassDef, owner: str, out: Observations) -> None:
    schema = None
    for statement in node.body:
        name, value = _assignment(statement)
        if name != "__table_args__":
            continue
        options = value.elts[-1] if isinstance(value, ast.Tuple) and value.elts else value
        if isinstance(options, ast.Dict):
            for key, entry in zip(options.keys, options.values, strict=True):
                if _string(key) == "schema":
                    schema = _string(entry)
                    if schema is None:
                        out.unknown(statement.lineno, "python.orm_schema_dynamic", "Dynamic schema")
                        return
    for statement in node.body:
        name, value = _assignment(statement)
        if name != "__tablename__":
            continue
        table = _string(value)
        if table is None:
            out.unknown(statement.lineno, "python.orm_table_dynamic", "Dynamic ORM table name")
            return
        if schema:
            table = f"{schema}.{table}"
        out.nodes[owner].metadata["orm_table"] = table
        properties = {}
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
            properties[prop] = column_name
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
        out.nodes[owner].metadata["orm_columns"] = properties
        return


def _orm_select(arg: ast.AST | None, selectors: set[str]) -> bool:
    while isinstance(arg, ast.Call):
        name = _name(arg.func)
        if name in selectors:
            return True
        if not isinstance(arg.func, ast.Attribute) or arg.func.attr not in {
            "where",
            "filter",
            "filter_by",
            "order_by",
            "join",
            "outerjoin",
            "limit",
            "offset",
            "options",
            "distinct",
            "group_by",
            "having",
        }:
            break
        arg = arg.func.value
    return False


def _sql_reference(
    owner: str, sql: str, value: ast.expr, rule: str, out: Observations,
    *, write_context: bool = False, sql_call_line: int | None = None,
) -> None:
    # Constant folding and escapes can produce logical lines that differ from physical lines.
    raw_lines = out.lines[value.lineno - 1 : value.end_lineno]
    literal_lines = len(raw_lines) == len(sql.split("\n")) and all(
        literal in raw for literal, raw in zip(sql.split("\n"), raw_lines, strict=True)
    )
    out.reference(
        owner,
        sql,
        "sql_statement",
        value.lineno,
        rule,
        qualifier="literal_lines" if literal_lines else None,
        metadata={
            **({"write_context": True} if write_context else {}),
            **({"sql_call_line": sql_call_line} if sql_call_line is not None else {}),
        },
    )


def _call(
    call: ast.Call,
    owner: str,
    out: Observations,
    bindings: dict[str, ast.expr],
    orm_selects: set[str],
    pipeline_aliases: dict[str, str],
) -> None:
    name = _name(call.func)
    receiver, _, method = name.rpartition(".")
    arg = call.args[0] if call.args else None
    if sql_load(call, pipeline_aliases):
        arg = arg or next((kw.value for kw in call.keywords if kw.arg in {"sql", "query"}), None)
        if isinstance(arg, ast.Name):
            assigned = bindings.get(arg.id)
            if assigned is not None and assigned.lineno <= arg.lineno:
                arg = assigned
        if arg is not None and (sql := _string(arg)) is not None:
            _sql_reference(
                owner, sql, arg, "ml.sql_load", out, write_context=True, sql_call_line=call.lineno,
            )
        else:
            out.unknown(call.lineno, "ml.dynamic_sql", "DataFrame SQL load is not static")
    elif method == "callproc":
        target = _string(arg)
        if target and re.fullmatch(_ORACLE_TARGET, target) and "DBMS_SQL" not in target.upper():
            out.reference(
                owner, target, "oracle_callable", call.lineno, "python.oracle_call",
                certainty=Certainty.INFERRED,
            )
        else:
            out.unknown(call.lineno, "python.oracle_call_dynamic", "Oracle callable is not static")
    elif name in {"text", "sqlalchemy.text"} or method in {"execute", "executemany"}:
        executing = method in {"execute", "executemany"}
        if executing and _orm_select(arg, orm_selects):
            return
        if isinstance(arg, ast.Name):
            assigned = bindings.get(arg.id)
            if assigned is not None and assigned.lineno <= arg.lineno:
                arg = assigned
        if (
            executing and isinstance(arg, ast.Call)
            and _name(arg.func) in {"text", "sqlalchemy.text"}
        ):
            arg = arg.args[0] if arg.args else None
            if isinstance(arg, ast.Name):
                assigned = bindings.get(arg.id)
                if assigned is not None and assigned.lineno <= arg.lineno:
                    arg = assigned
        sql = _string(arg)
        if sql is None and isinstance(arg, ast.Name):
            out.unknown(call.lineno, "python.sql_name", "SQL name binding is unresolved")
        elif sql is None:
            out.unknown(call.lineno, "python.sql_dynamic", "SQL expression is not a string literal")
        elif arg is not None:
            block = _ORACLE_BLOCK.fullmatch(sql)
            if block and executing and "DBMS_SQL" not in block[1].upper():
                out.reference(
                    owner, block[1], "oracle_callable", call.lineno, "python.oracle_call",
                    certainty=Certainty.INFERRED,
                )
            elif executing and re.match(r"\s*(BEGIN|DECLARE)\b", sql, re.I):
                out.unknown(call.lineno, "python.oracle_call_dynamic", "Unsupported PL/SQL block")
            elif not re.match(r"\s*(BEGIN|DECLARE)\b", sql, re.I):
                _sql_reference(owner, sql, arg, "python.embedded_sql", out, write_context=executing)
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
