"""Extract a small, static subset of SQLAlchemy statement construction."""

import ast
from collections import Counter
from hashlib import sha256

from impactanalyser.core.observations import Observations
from impactanalyser.core.sql_access import READ


def dotted(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (prefix := dotted(node.value)):
        return f"{prefix}.{node.attr}"
    return ""


def orm_names(
    tree: ast.Module, scope_nodes: list[ast.AST], module: str, is_package: bool,
) -> dict[str, str]:
    """Only unconditional, unambiguous module-level imports establish aliases."""
    names = {
        node.name: f"{module}.{node.name}" for node in tree.body if isinstance(node, ast.ClassDef)
    }
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            package = module.split(".") if is_package else module.split(".")[:-1]
            if node.level > len(package):
                continue
            prefix = [*package[: len(package) - node.level + 1]] if node.level else []
            if node.module:
                prefix.append(node.module)
            for alias in node.names:
                names[alias.asname or alias.name] = ".".join([*prefix, alias.name])
    counts: Counter[str] = Counter()
    for child in scope_nodes:
        if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            counts[child.id] += 1
        elif isinstance(child, ast.alias):
            counts[child.asname or child.name.split(".")[0]] += 1
        elif isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            counts[child.name] += 1
    return {name: target for name, target in names.items() if counts[name] == 1}


_SELECT_CHAIN = {
    "where",
    "filter",
    "filter_by",
    "order_by",
    "limit",
    "offset",
    "options",
    "distinct",
    "group_by",
    "having",
    "returning",
}


def _resolved(node: ast.AST | None, names: dict[str, str]) -> str:
    base, dot, attr = dotted(node).partition(".")
    return names[base] + dot + attr if base in names else ""


def _model(
    expression: ast.expr,
    names: dict[str, str],
    bindings: dict[str, ast.expr],
) -> str:
    if isinstance(expression, ast.Name) and expression.id in bindings:
        assigned = bindings[expression.id]
        if isinstance(assigned, ast.Call) and assigned.lineno <= expression.lineno:
            return _resolved(assigned.func, names)
    if isinstance(expression, ast.Call):
        return _resolved(expression.func, names)
    return _resolved(expression, names)


def orm_access(
    call: ast.Call,
    owner: str,
    out: Observations,
    bindings: dict[str, ast.expr],
    names: dict[str, str],
) -> bool:
    """Only emit mutations where a supported statement is passed to an executor."""
    method = dotted(call.func).rsplit(".", 1)[-1]
    if method not in {"delete", "execute", "executemany", "scalar", "scalars"} or not call.args:
        return False
    statement = call.args[0]
    if method == "delete":
        receiver = dotted(call.func).rsplit(".", 1)[0]
        if receiver not in {"session", "db", "self.session", "self._session"} or not any(
            target.startswith("sqlalchemy") for target in names.values()
        ):
            return False
        instance = bindings.get(statement.id) if isinstance(statement, ast.Name) else statement
        target = (
            _resolved(instance.func, names)
            if isinstance(instance, ast.Call) and instance.lineno <= statement.lineno else ""
        )
        if target:
            _emit(out, owner, target, call, "DELETE", ())
            return True
        return False
    if isinstance(statement, ast.Name):
        assigned = bindings.get(statement.id)
        if assigned is not None and assigned.lineno <= statement.lineno:
            statement = assigned
    current = statement
    properties: list[str] = []
    dynamic = False
    unsupported = False
    while isinstance(current, ast.Call):
        operation = _resolved(current.func, names)
        if operation in {"sqlalchemy.update", "sqlalchemy.insert", "sqlalchemy.delete"}:
            target = _model(current.args[0], names, bindings) if len(current.args) == 1 else ""
            if target and not dynamic and not unsupported:
                _emit(
                    out,
                    owner,
                    target,
                    call,
                    operation.split(".")[-1].upper(),
                    tuple(properties),
                    statement,
                )
            else:
                out.unknown(call.lineno, "python.orm_write_dynamic", "ORM mutation needs review")
            return True
        if operation == "sqlalchemy.select":
            if not unsupported:
                for arg in current.args:
                    if target := _model(arg, names, bindings):
                        _emit(out, owner, target, call, "SELECT", ())
            return True
        if not isinstance(current.func, ast.Attribute):
            break
        if current.func.attr == "values":
            properties.extend(kw.arg for kw in current.keywords if kw.arg is not None)
            dynamic |= bool(current.args) or any(kw.arg is None for kw in current.keywords)
        elif current.func.attr not in _SELECT_CHAIN:
            unsupported = True
        current = current.func.value
    return False


def _emit(
    out: Observations,
    owner: str,
    target: str,
    call: ast.Call,
    operation: str,
    properties: tuple[str, ...],
    statement: ast.expr | None = None,
) -> None:
    access = (
        READ
        if operation == "SELECT"
        else {
            "access": "write",
            "operation": operation,
            "fingerprint": sha256(ast.dump(statement or call).encode()).hexdigest(),
        }
    )
    out.reference(
        owner,
        target,
        "orm_access",
        call.lineno,
        "python.orm_access",
        metadata={**access, "orm_properties": properties},
    )
