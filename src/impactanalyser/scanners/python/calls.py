"""Extract bounded static call observations from Python syntax."""

import ast
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

from impactanalyser.core.models import Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.core.python_signature import Binding, PythonParameter, PythonSignature

_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_DYNAMIC = {"getattr", "setattr", "eval", "exec", "__import__"}


@dataclass(frozen=True)
class _Binding:
    target: str
    kind: str
    line: int = 0


def _dotted(node: ast.AST | None) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return [*head, node.attr] if head else []
    return []


def _nodes(body: list[ast.stmt]) -> list[ast.AST]:
    pending: list[ast.AST] = list(reversed(body))
    result: list[ast.AST] = []
    while pending:
        node = pending.pop()
        result.append(node)
        if not isinstance(node, (*_DEFINITIONS, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))
    return result


def _body_digest(body: list[ast.stmt]) -> str:
    # A docstring is metadata; the rest of the body can change observable behavior.
    if body and isinstance(body[0], ast.Expr):
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            body = body[1:]
    return sha256(ast.dump(ast.Module(body=body, type_ignores=[])).encode()).hexdigest()


def _shadowed_members(body: list[ast.stmt]) -> set[str]:
    names = {
        node.id for node in _nodes(body)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))
    }
    for member in body:
        if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = [*member.args.posonlyargs, *member.args.args]
        if not positional or any(
            _dotted(item) == ["staticmethod"] for item in member.decorator_list
        ):
            continue
        receiver = positional[0].arg
        names.update(
            node.attr for node in _nodes(member.body)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, (ast.Store, ast.Del))
            and isinstance(node.value, ast.Name)
            and node.value.id == receiver
        )
    return names


def _signature(
    function: ast.FunctionDef | ast.AsyncFunctionDef, method: bool
) -> PythonSignature:
    args = function.args
    decorators = [_dotted(item) for item in function.decorator_list]
    binding: Binding = "function"
    if method:
        binding = "instance"
        if decorators == [["classmethod"]]:
            binding = "class"
        elif decorators == [["staticmethod"]]:
            binding = "static"
    known_descriptor = binding in {"class", "static"}
    parameters = []
    default_start = len(args.posonlyargs) + len(args.args) - len(args.defaults)
    for i, item in enumerate((*args.posonlyargs, *args.args)):
        parameters.append(PythonParameter(
            name=item.arg,
            kind="positional-only" if i < len(args.posonlyargs) else "positional-or-keyword",
            has_default=i >= default_start,
        ))
    if args.vararg:
        parameters.append(PythonParameter(name=args.vararg.arg, kind="var-positional"))
    parameters.extend(
        PythonParameter(name=arg.arg, kind="keyword-only", has_default=default is not None)
        for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
    )
    if args.kwarg:
        parameters.append(PythonParameter(name=args.kwarg.arg, kind="var-keyword"))
    return PythonSignature(
        binding=binding,
        parameters=tuple(parameters),
        has_unknown_decorator=bool(decorators) and not known_descriptor,
    )


class _Calls:
    def __init__(
        self, out: Observations, module: str, scopes: dict[tuple[int | None, str], str]
    ) -> None:
        self.out = out
        self.module = module
        self.scopes = scopes
        self.shadowed_members: dict[str, set[str]] = {}

    def _prefix(self, stmt: ast.ImportFrom) -> str | None:
        if not stmt.level:
            return stmt.module or ""
        package = self.module.split(".")
        if PurePosixPath(self.out.file).name != "__init__.py":
            package.pop()
        if stmt.level > len(package):
            return None
        return ".".join([*package[: len(package) - stmt.level + 1], stmt.module or ""]).rstrip(".")

    def _locals(
        self,
        body: list[ast.stmt],
        nodes: list[ast.AST],
        qualified: str,
        inherited: dict[str, _Binding],
        args: ast.arguments | None,
    ) -> dict[str, _Binding]:
        counts: Counter[str] = Counter()
        for node in nodes:
            if isinstance(node, _DEFINITIONS):
                counts[node.name] += 1
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                counts[node.id] += 1
            elif isinstance(node, ast.alias):
                counts[node.asname or node.name.split(".")[0]] += 1
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                counts.update(node.names)
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                counts[node.name] += 1
            elif isinstance(node, ast.MatchMapping) and node.rest:
                counts[node.rest] += 1

        arguments = [*args.posonlyargs, *args.args, *args.kwonlyargs] if args else []
        if args and args.vararg:
            arguments.append(args.vararg)
        if args and args.kwarg:
            arguments.append(args.kwarg)
        counts.update(arg.arg for arg in arguments)
        result = {name: binding for name, binding in inherited.items() if name not in counts}
        for stmt in body:
            if isinstance(stmt, _DEFINITIONS) and counts[stmt.name] == 1:
                result[stmt.name] = _Binding(
                    f"{qualified}.{stmt.name}",
                    "class" if isinstance(stmt, ast.ClassDef) else "direct",
                    stmt.lineno,
                )
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                prefix = self._prefix(stmt) if isinstance(stmt, ast.ImportFrom) else ""
                if prefix is None:
                    continue
                for alias in stmt.names:
                    name = alias.asname or alias.name.split(".")[0]
                    if name != "*" and counts[name] == 1:
                        imported = alias.name if alias.asname else name
                        if prefix:
                            imported = f"{prefix}.{alias.name}"
                        result[name] = _Binding(imported, "import", stmt.lineno)
        for arg in arguments:
            if counts[arg.arg] == 1:
                inferred = self._type(arg.annotation, result)
                if inferred:
                    result[arg.arg] = _Binding(inferred, "instance")
        for stmt in body:
            value: ast.expr | None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target, value = stmt.targets[0], stmt.value
            elif isinstance(stmt, ast.AnnAssign):
                target, value = stmt.target, stmt.value
            else:
                continue
            if not isinstance(target, ast.Name) or counts[target.id] != 1:
                continue
            inferred = self._type(value.func, result) if isinstance(value, ast.Call) else ""
            if not inferred and isinstance(stmt, ast.AnnAssign):
                inferred = self._type(stmt.annotation, result)
            if inferred:
                result[target.id] = _Binding(inferred, "instance", stmt.lineno)
            else:
                parts = _dotted(value)
                original = result.get(parts[0]) if parts else None
                if (
                    original and original.line < stmt.lineno
                    and original.kind in {"direct", "import", "callable_alias"}
                ):
                    symbol = ".".join([original.target, *parts[1:]])
                    result[target.id] = _Binding(symbol, "callable_alias", stmt.lineno)
        return result

    @staticmethod
    def _type(expr: ast.AST | None, bindings: dict[str, _Binding]) -> str:
        parts = _dotted(expr)
        bound = bindings.get(parts[0]) if parts else None
        if bound and bound.kind in {"class", "import"}:
            return ".".join([bound.target, *parts[1:]])
        return ""

    def walk(
        self,
        body: list[ast.stmt],
        owner: str,
        qualified: str,
        inherited: dict[str, _Binding],
        *,
        args: ast.arguments | None = None,
        class_owner: str = "",
        receiver: tuple[str, _Binding] | None = None,
    ) -> None:
        nodes = _nodes(body)
        local = self._locals(body, nodes, qualified, inherited, args)
        if receiver and not any(
            isinstance(node, ast.Name)
            and isinstance(node.ctx, (ast.Store, ast.Del))
            and node.id == receiver[0]
            for node in nodes
        ):
            local[receiver[0]] = receiver[1]
        for node in nodes:
            if isinstance(node, ast.Call):
                self._call(node, owner, local)
            elif isinstance(node, _DEFINITIONS):
                child_id = self.scopes.get((node.lineno, node.name))
                if child_id is None:
                    continue
                child_name = f"{qualified}.{node.name}"
                if isinstance(node, ast.ClassDef):
                    self.shadowed_members[child_name] = _shadowed_members(node.body)
                    self.walk(node.body, child_id, child_name, local, class_owner=child_name)
                    continue
                self.out.nodes[child_id].metadata["body_digest"] = _body_digest(node.body)
                signature = _signature(node, bool(class_owner))
                self.out.nodes[child_id].metadata["python_signature"] = signature.model_dump(
                    mode="json"
                )
                positional = [*node.args.posonlyargs, *node.args.args]
                method_receiver = None
                if positional and signature.binding in {"class", "instance"}:
                    binding = "class_receiver" if signature.binding == "class" else "receiver"
                    method_receiver = (positional[0].arg, _Binding(class_owner, binding))
                visible = inherited if class_owner else local
                enclosing = {
                    name: _Binding(binding.target, binding.kind)
                    for name, binding in visible.items()
                }
                self.walk(
                    node.body, child_id, child_name, enclosing,
                    args=node.args, receiver=method_receiver,
                )

    def _call(self, node: ast.Call, owner: str, bindings: dict[str, _Binding]) -> None:
        parts = _dotted(node.func)
        if not parts:
            member = node.func
            while isinstance(member, ast.Attribute) and isinstance(member.value, ast.Call):
                member = member.value.func
                receiver = _dotted(member)
                binding = bindings.get(receiver[0]) if receiver else None
                if binding and ".".join([binding.target, *receiver[1:]]) in {
                    "sqlalchemy.select", "sqlalchemy.insert", "sqlalchemy.update",
                    "sqlalchemy.delete",
                }:
                    return  # The relational adapter owns SQLAlchemy query chains.
            if isinstance(node.func, (ast.Call, ast.Subscript, ast.Attribute)):
                self.out.unknown(node.lineno, "python.call_dynamic", "Computed call target")
            return
        if len(parts) == 1 and parts[0] in _DYNAMIC:
            self.out.unknown(node.lineno, "python.call_dynamic", "Dynamic Python dispatch")
            return
        bound = bindings.get(parts[0])
        if not bound or bound.line > node.lineno or bound.line == node.lineno:
            return
        target = ".".join([bound.target, *parts[1:]])
        implicit = bound.kind in {"instance", "receiver", "class_receiver"}
        if implicit and len(parts) != 2:
            if len(parts) > 2:
                self.out.unknown(node.lineno, "python.call_dynamic", "Chained receiver dispatch")
            return
        if len(parts) == 2 and parts[1] in self.shadowed_members.get(bound.target, ()):
            self.out.unknown(node.lineno, "python.call_dynamic", "Callable attribute is reassigned")
            return
        metadata: dict[str, object] = {"call_shape": {
            "positional_count": sum(not isinstance(arg, ast.Starred) for arg in node.args),
            "keywords": [kw.arg for kw in node.keywords if kw.arg is not None],
            "starred": any(isinstance(arg, ast.Starred) for arg in node.args),
            "double_starred": any(kw.arg is None for kw in node.keywords),
            "bound_receiver": implicit,
        }}
        if bound.kind == "class_receiver":
            metadata["receiver_access"] = "class"
        self.out.reference(
            owner, target, "python_callable", node.lineno, "python.call",
            certainty=Certainty.INFERRED
            if bound.kind in {"instance", "callable_alias"} else Certainty.CONFIRMED,
            metadata=metadata,
        )


def observe_calls(
    tree: ast.Module,
    out: Observations,
    module: str,
    owner: str,
    scopes: dict[tuple[int | None, str], str],
) -> None:
    _Calls(out, module, scopes).walk(tree.body, owner, module, {})
