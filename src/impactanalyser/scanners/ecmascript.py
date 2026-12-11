"""Bounded static observations from JavaScript, TypeScript, and TSX syntax."""

import re
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from posixpath import normpath

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from impactanalyser.core.identifiers import ecmascript_symbol_id
from impactanalyser.core.models import AdapterResult, Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.core.positional_signature import PositionalParameter, PositionalSignature

_JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs"}
_FUNCTIONS = {"function_declaration", "generator_function_declaration", "method_definition"}
_CLASSES = {"class_declaration", "abstract_class_declaration"}
_EXPRESSIONS = {"arrow_function", "function_expression", "generator_function"}
_HTTP = {"get", "post", "put", "patch", "delete", "head", "options"}
_IDENTIFIER = {
    "identifier",
    "property_identifier",
    "type_identifier",
    "shorthand_property_identifier",
}
_DECORATORS = {"Entity", "Column", "PrimaryColumn", "JoinColumn"}


def _text(node: Node | None) -> str:
    return (node.text or b"").decode() if node else ""


def _field(node: Node, name: str) -> Node | None:
    return node.child_by_field_name(name)


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _children(node: Node | None) -> list[Node]:
    return [child for child in node.named_children if child.type != "comment"] if node else []


def _options(node: Node | None) -> dict[str, Node]:
    return {
        _text(_field(child, "key")).strip("'\""): value
        for child in _children(node)
        if child.type == "pair" and (value := _field(child, "value")) is not None
    }


def _unwrap(node: Node | None) -> Node | None:
    while node and node.type in {"await_expression", "parenthesized_expression"}:
        node = node.named_child(0)
    return node


def _literal(node: Node | None, *, route: bool = False) -> str | None:
    if not node or node.type not in {"string", "template_string"}:
        return None
    parts = []
    for child in node.named_children:
        if child.type == "string_fragment":
            parts.append(_text(child))
        elif (
            route
            and child.type == "template_substitution"
            and (expression := child.named_child(0)) is not None
            and expression.type in {"identifier", "member_expression"}
        ):
            parts.append("{}")
        else:
            return None
    return "".join(parts)


def _parameters(node: Node) -> tuple[PositionalParameter, ...] | None:
    single = _field(node, "parameter")
    raw = [single] if single else _children(_field(node, "parameters"))
    result = []
    for parameter in raw:
        pattern = _field(parameter, "pattern") or _field(parameter, "left") or parameter
        rest = pattern.type == "rest_pattern"
        if rest:
            pattern = pattern.named_child(0) or pattern
        if pattern.type not in {"identifier", "object_pattern", "array_pattern"}:
            return None
        if _text(pattern) == "this":
            continue  # TypeScript pseudo-parameter has no call-site argument.
        annotation = _field(parameter, "type")
        object_type = next((c for c in _children(annotation) if c.type == "object_type"), None)
        required_properties = tuple(
            _text(name)
            for child in _children(object_type)
            if child.type == "property_signature"
            and not any(c.type == "?" for c in child.children)
            and (name := _field(child, "name")) is not None
            and name.type == "property_identifier"
        )
        result.append(
            PositionalParameter(
                name=_text(pattern),
                optional=(
                    parameter.type in {"optional_parameter", "assignment_pattern"}
                    or _field(parameter, "value") is not None
                ),
                rest=rest,
                type=_text(annotation).removeprefix(":").strip() if annotation else None,
                required_properties=required_properties,
            )
        )
    return tuple(result)


def _digest(body: Node | None) -> str | None:
    if body is None:
        return None
    leaves = []
    pending = [body]
    while pending:
        item = pending.pop()
        if item.type == "comment":
            continue
        if item.child_count:
            pending.extend(reversed(item.children))
        else:
            leaves.append(item.text or b"")
    return sha256(b"\0".join(leaves)).hexdigest()


@dataclass
class _Scope:
    owner: str
    name: str = ""
    class_name: str = ""
    parent: "_Scope | None" = None
    names: Counter[str] = field(default_factory=Counter)
    bindings: dict[str, Node] = field(default_factory=dict)
    declarations: dict[str, str] = field(default_factory=dict)

    def registered(self, name: str) -> bool:
        return name in self.names or (self.parent is not None and self.parent.registered(name))

    def lookup(self, name: str, before: int) -> Node | None:
        scope: _Scope | None = self
        while scope:
            if name in scope.names:
                binding = scope.bindings.get(name)
                return (
                    binding
                    if binding and scope.names[name] == 1 and binding.end_byte <= before
                    else None
                )
            scope = scope.parent
        return None

    def callable(self, name: str) -> str | None:
        scope: _Scope | None = self
        while scope:
            if scope.names[name]:
                return scope.declarations.get(name) if scope.names[name] == 1 else None
            scope = scope.parent
        return None


class _Scanner:
    def __init__(self, source: str, file: str, language: str) -> None:
        suffix = PurePosixPath(file).suffix.lower()
        path = PurePosixPath(file).with_suffix("")
        self.module = ".".join(path.parts)
        self.language = language
        grammar = (
            tree_sitter_javascript.language()
            if suffix in _JS_SUFFIXES
            else tree_sitter_typescript.language_tsx()
            if suffix == ".tsx"
            else tree_sitter_typescript.language_typescript()
        )
        self.tree = Parser(Language(grammar)).parse(source.encode())
        self.out = Observations(language, file, source)
        self.root = _Scope(
            self.out.node(
                self.symbol("<module>"),
                self.module,
                "module",
                1,
                "ecma.module",
            )
        )
        self.scopes: dict[int, _Scope] = {}
        self.aliases: dict[str, tuple[str, str]] = {}
        self.exports: dict[str, set[str]] = {}
        self.node_scopes: dict[int, _Scope] = {}
        self.entity_tables: dict[str, str] = {}

    def symbol(self, name: str) -> str:
        return ecmascript_symbol_id(self.language, self.module, name)

    def slot(self, name: str, path: str, symbol: str, node: Node) -> None:
        self.root.names[name] += 1
        self.aliases[name] = (path, symbol)
        if path.startswith(".") and not path.startswith("..."):
            self.out.reference(
                self.root.owner,
                symbol,
                "ecma_import",
                _line(node),
                "ecma.import",
                metadata={"module_path": self.path(path)},
            )

    def path(self, path: str) -> str:
        return normpath(str(PurePosixPath(self.out.file).parent / path))

    def imports(self, node: Node) -> None:
        source = _literal(_field(node, "source"))
        if not source:
            return
        clause = next((item for item in node.named_children if item.type == "import_clause"), None)
        if clause is None and source.startswith(("./", "../")):
            self.out.reference(
                self.root.owner,
                "*",
                "ecma_import",
                _line(node),
                "ecma.import",
                metadata={"module_path": self.path(source)},
            )
        for part in _children(clause):
            if part.type == "identifier":
                self.slot(_text(part), source, "default", part)
            elif part.type == "namespace_import":
                self.slot(_text(part.named_child(0)), source, "*", part)
            elif part.type == "named_imports":
                for spec in _children(part):
                    original = _text(_field(spec, "name"))
                    self.slot(_text(_field(spec, "alias")) or original, source, original, spec)

    def commonjs(self, node: Node, pattern: Node, value: Node | None, scope: _Scope) -> bool:
        if scope is not self.root or not value or value.type != "call_expression":
            return False
        if _text(_field(value, "function")) != "require":
            return False
        args = _children(_field(value, "arguments"))
        if not args or (source := _literal(args[0])) is None:
            self.out.unknown(_line(node), "ecma.dynamic_import", "Computed CommonJS module path")
            return False
        if pattern.type == "identifier":
            self.slot(_text(pattern), source, "*", node)
            return True
        if pattern.type == "object_pattern":
            for prop in _children(pattern):
                if prop.type == "shorthand_property_identifier_pattern":
                    self.slot(_text(prop), source, _text(prop), prop)
                elif prop.type == "pair_pattern":
                    self.slot(
                        _text(_field(prop, "value")), source, _text(_field(prop, "key")), prop
                    )
            return True
        return False

    def declaration(self, node: Node, scope: _Scope, name: str, kind: str) -> _Scope:
        qualified = f"{scope.name}.{name}" if scope.name else name
        identity = self.symbol(qualified)
        params = _parameters(node) if kind == "function" else None
        info: dict[str, object] = {"qualified_name": qualified}
        if kind == "function":
            info["ecma_callable"] = True
            if params is None:
                self.out.unknown(_line(node), "ecma.parameters", "Unsupported parameter pattern")
            else:
                info["positional_signature"] = PositionalSignature(
                    parameters=params,
                    accepts_excess=self.language == "javascript",
                ).model_dump(mode="json")
            info["body_digest"] = _digest(_field(node, "body"))
        if kind == "class":
            info["ecma_callable"] = True
        self.out.node(identity, name, kind, _line(node), "ecma.declaration", **info)
        scope.names[name] += 1
        scope.declarations[name] = identity
        inner = _Scope(
            identity,
            qualified,
            qualified if kind == "class" else scope.class_name,
            scope,
        )
        for parameter in params or ():
            if parameter.name.isidentifier():
                inner.names[parameter.name] += 1
            else:
                for name in re.findall(r"\b[A-Za-z_$][\w$]*\b", parameter.name):
                    inner.names[name] += 1
        self.scopes[node.id] = inner
        return inner

    def collect(self) -> None:
        pending = [(self.tree.root_node, self.root)]
        while pending:
            node, scope = pending.pop()
            outer = scope
            self.node_scopes[node.id] = scope
            if node.type == "ERROR":
                self.out.unknown(_line(node), "ecma.syntax", "Parser recovered invalid syntax")
                continue
            if node.type == "import_statement" and scope is self.root:
                self.imports(node)
                continue
            if node.type in _FUNCTIONS | _CLASSES:
                name_node = _field(node, "name")
                if name_node and name_node.type in _IDENTIFIER:
                    name = _text(name_node)
                    kind = "class" if node.type in _CLASSES else "function"
                    scope = self.declaration(node, scope, name, kind)
                    parent = node.parent
                    if parent and parent.type == "export_statement" and scope.parent is self.root:
                        export_name = (
                            "default" if any(c.type == "default" for c in parent.children) else name
                        )
                        self.exports.setdefault(name, set()).add(export_name)
                else:
                    self.out.unknown(_line(node), "ecma.declaration", "Computed declaration name")
            elif node.type == "variable_declarator" and (pattern := _field(node, "name")):
                value = _field(node, "value")
                if self.commonjs(node, pattern, value, scope):
                    continue
                if pattern.type != "identifier":
                    for name in re.findall(r"\b[A-Za-z_$][\w$]*\b", _text(pattern)):
                        scope.names[name] += 1
                else:
                    name = _text(pattern)
                    if value and value.type in _EXPRESSIONS:
                        inner = self.declaration(value, scope, name, "function")
                        pending.append((value, inner))
                        if (
                            node.parent
                            and node.parent.parent
                            and node.parent.parent.type == "export_statement"
                        ):
                            self.exports.setdefault(name, set()).add(name)
                        continue
                    scope.names[name] += 1
                    if value:
                        scope.bindings[name] = value
            elif node.type in {"assignment_expression", "augmented_assignment_expression"}:
                left = _field(node, "left")
                if left and left.type == "identifier":
                    current: _Scope | None = scope
                    while current and not current.names[_text(left)]:
                        current = current.parent
                    (current or scope).names[_text(left)] += 1
                if scope is self.root:
                    self.commonjs_exports(node, left, _field(node, "right"))
            elif node.type in _EXPRESSIONS and node.id not in self.scopes:
                self.out.unknown(_line(node), "ecma.callback", "Anonymous callable is not linked")
                continue
            elif node.type == "export_specifier" and scope is self.root:
                parent = node.parent
                exporting = parent.parent if parent else None
                if exporting and not _field(exporting, "source"):
                    name = _text(_field(node, "name"))
                    self.exports.setdefault(name, set()).add(_text(_field(node, "alias")) or name)
                else:
                    self.out.unknown(
                        _line(node), "ecma.reexport", "Module re-export needs resolution"
                    )
            self.node_scopes[node.id] = scope
            pending.extend((child, scope) for child in reversed(_children(node)))
            if outer is not scope and node.type in _CLASSES:
                self.entity(node, scope)
        for name, exported in self.exports.items():
            if identity := self.root.declarations.get(name):
                self.out.nodes[identity].metadata["exports"] = sorted(exported)

    def commonjs_exports(self, node: Node, left: Node | None, right: Node | None) -> None:
        if not left or not right:
            return
        name = _text(left)
        if name == "module.exports" and right.type == "object":
            for item in _children(right):
                if item.type == "shorthand_property_identifier":
                    self.exports.setdefault(_text(item), set()).add(_text(item))
                elif item.type == "pair":
                    self.exports.setdefault(_text(_field(item, "value")), set()).add(
                        _text(_field(item, "key")),
                    )
        elif right.type == "identifier" and name == "module.exports":
            self.exports.setdefault(_text(right), set()).add("default")
        elif right.type == "identifier" and name.startswith(("exports.", "module.exports.")):
            self.exports.setdefault(_text(right), set()).add(name.rsplit(".", 1)[-1])
        elif name.startswith(("exports.", "module.exports")):
            self.out.unknown(_line(node), "ecma.exports", "Computed CommonJS export")

    def package(self, name: str, scope: _Scope) -> tuple[str, str] | None:
        current: _Scope | None = scope
        while current:
            if count := current.names[name]:
                return self.aliases.get(name) if current is self.root and count == 1 else None
            current = current.parent
        return None

    def entity(self, node: Node, scope: _Scope) -> None:
        for decorator in (c for c in node.named_children if c.type == "decorator"):
            expression = decorator.named_child(0)
            if not expression or expression.type != "call_expression":
                continue
            name = _text(_field(expression, "function")).rsplit(".", 1)[-1]
            if name != "Entity":
                continue
            args = _children(_field(expression, "arguments"))
            if not args:
                continue
            options = _options(args[0])
            table = _literal(options.get("name")) or _literal(args[0])
            schema = _literal(options.get("schema"))
            if not table:
                self.out.unknown(_line(decorator), "ecma.dynamic_orm", "Computed entity table")
                continue
            qualified = f"{schema}.{table}" if schema else table
            self.entity_tables[scope.class_name] = qualified
            self.out.reference(scope.owner, qualified, "table", _line(decorator), "ecma.orm_table")

    def column(self, decorator: Node, scope: _Scope, table: str) -> None:
        expression = decorator.named_child(0)
        if not expression:
            return
        function = _field(expression, "function")
        if _text(function).rsplit(".", 1)[-1] not in _DECORATORS - {"Entity"}:
            return
        args = _children(_field(expression, "arguments"))
        options = _options(args[0]) if args else {}
        name = _literal(options.get("name"))
        parent = decorator.parent
        if not name and not options.get("name") and parent is not None:
            name = _text(_field(parent, "name"))
        if name:
            self.out.reference(
                scope.owner,
                f"{table}.{name}",
                "column",
                _line(decorator),
                "ecma.orm_column",
            )
        else:
            self.out.unknown(_line(decorator), "ecma.dynamic_orm", "Computed entity column")

    def module_call(
        self,
        scope: _Scope,
        name: str,
        target: str | tuple[str, str],
        node: Node,
        args: list[Node],
        *,
        certainty: Certainty = Certainty.CONFIRMED,
        exported_receiver: str | None = None,
    ) -> None:
        shape = {
            "positional_count": len(args),
            "starred": any(argument.type == "spread_element" for argument in args),
            "object_properties": [
                sorted(
                    set(_options(argument))
                    | {
                        _text(c)
                        for c in _children(argument)
                        if c.type == "shorthand_property_identifier"
                    }
                )
                if argument.type == "object"
                and all(
                    c.type == "shorthand_property_identifier"
                    or (
                        c.type == "pair"
                        and (key := _field(c, "key")) is not None
                        and key.type in {"string", "property_identifier"}
                    )
                    for c in _children(argument)
                )
                else None
                for argument in args
            ],
        }
        metadata: dict[str, object] = {"call_shape": shape}
        if exported_receiver is not None:
            metadata["exported_receiver"] = exported_receiver
        if isinstance(target, tuple):
            file, name = target
            metadata["module_path"] = self.path(file)
        else:
            name = target
        self.out.reference(
            scope.owner,
            name,
            "ecma_callable",
            _line(node),
            "ecma.call",
            certainty=certainty,
            metadata=metadata,
        )

    def request(self, call: Node, scope: _Scope) -> tuple[str, str] | None:
        function = _field(call, "function")
        args = _children(_field(call, "arguments"))
        if not function or not args:
            return None
        raw = _text(function)
        receiver, _, method = raw.partition(".")
        imported = self.package(receiver, scope)
        if raw == "fetch" and not scope.registered("fetch"):
            raw_method = _options(args[1]).get("method") if len(args) > 1 else None
            verb = (_literal(raw_method) or "").lower() if raw_method else "get"
        elif (receiver == "axios" or (imported and imported[0] == "axios")) and method in _HTTP:
            if imported is None and scope.registered(receiver):
                return None
            verb = method
        else:
            return None
        route = _literal(args[0], route=True)
        if verb not in _HTTP or not route or not route.startswith("/") or route.startswith("//"):
            return "", ""
        path = route.partition("?")[0]
        if any("{" in segment and segment != "{}" for segment in path.split("/")):
            return "", ""
        return verb.upper(), path

    def sql(self, node: Node, scope: _Scope, function: Node, args: list[Node]) -> bool:
        receiver = _text(_field(function, "object"))
        method = _text(_field(function, "property"))
        if method not in {"query", "raw", "execute", "$queryRaw", "$executeRaw"} or not (
            receiver and args
        ):
            return False
        root = receiver.partition(".")[0]
        imported = self.package(root, scope)
        known = {"pg", "pool", "knex", "connection", "database", "db", "client", "mysql"}
        is_prisma = method.startswith("$") and root == "prisma"
        drivers = {"pg": "postgres", "knex": None, "mysql2": "mysql", "mssql": "tsql"}
        value = _unwrap(scope.lookup(root, node.start_byte))
        if value is not None and value.type in {"new_expression", "call_expression"}:
            factory = _field(
                value, "constructor" if value.type == "new_expression" else "function"
            )
            imported = self.package(_text(factory).partition(".")[0], scope)
        driver = imported[0] if imported else None
        recognized = driver in drivers or driver in {"@prisma/client", "prisma"}
        if not recognized and (scope.registered(root) or not (is_prisma or root in known)):
            return False
        value = args[0]
        if value.type == "identifier":
            value = scope.lookup(_text(value), node.start_byte) or value
        sql = _literal(value)
        if not sql:
            self.out.unknown(_line(node), "ecma.dynamic_sql", "SQL text is not a static string")
        else:
            metadata: dict[str, object] = {"write_context": True}
            if driver and (dialect := drivers.get(driver)):
                metadata["dialect"] = dialect
            if not recognized:
                metadata["heuristic_sql_receiver"] = True
            self.out.reference(
                scope.owner,
                sql,
                "sql_statement",
                _line(value),
                "ecma.sql",
                metadata=metadata,
                qualifier="literal_lines" if value.type == "template_string" else None,
            )
        return True

    def response_property(self, node: Node, scope: _Scope) -> None:
        obj, prop = _field(node, "object"), _field(node, "property")
        if not obj or obj.type != "identifier" or not prop:
            return
        value = _unwrap(scope.lookup(_text(obj), node.start_byte))
        if not value:
            return
        if value.type == "call_expression":
            reader = _field(value, "function")
            if not reader or _text(_field(reader, "property")) != "json":
                return
            received = _field(reader, "object")
        elif value.type == "member_expression" and _text(_field(value, "property")) == "data":
            received = _field(value, "object")
        else:
            return
        if not received:
            return
        call = _unwrap(scope.lookup(_text(received), node.start_byte))
        if (
            call
            and call.type == "call_expression"
            and (route := self.request(call, scope))
            and all(route)
        ):
            self.out.reference(
                scope.owner,
                _text(prop),
                "ecma_response_property",
                _line(node),
                "ecma.response",
                metadata={"method": route[0], "path": route[1]},
            )

    def call(self, node: Node, scope: _Scope) -> None:
        function = _field(node, "function") or _field(node, "constructor")
        arguments = _field(node, "arguments")
        args = (
            [arguments]
            if arguments and arguments.type == "template_string"
            else _children(arguments)
        )
        if not function:
            return
        name = _text(function)
        if name in {"eval", "Function", "import"} or function.type == "subscript_expression":
            self.out.unknown(_line(node), "ecma.dynamic_call", "Dynamic callable or module")
            return
        if request := self.request(node, scope):
            if all(request):
                self.out.reference(
                    scope.owner,
                    request[1],
                    "ecma_operation",
                    _line(node),
                    "ecma.http",
                    metadata={"method": request[0]},
                )
            else:
                self.out.unknown(
                    _line(node), "ecma.dynamic_url", "URL or HTTP method is not static"
                )
            return
        if self.sql(node, scope, function, args):
            return
        if name.startswith("prisma."):
            self.out.unknown(
                _line(node), "ecma.prisma_mapping", "Prisma model or dynamic query needs mapping"
            )
            return
        if function.type == "identifier":
            imported = self.package(name, scope)
            if imported and imported[0].startswith(".") and imported[1] != "*":
                self.module_call(scope, name, imported, node, args)
            elif target := scope.callable(name):
                self.module_call(scope, name, target, node, args)
            elif not imported and not scope.registered(name):
                # A base declaration may have been removed in the comparison.
                self.module_call(scope, name, self.symbol(name), node, args)
            elif not imported and scope.registered(name):
                value = scope.lookup(name, node.start_byte)
                if (
                    value
                    and value.type == "identifier"
                    and (target := scope.callable(_text(value)))
                ):
                    self.module_call(scope, name, target, node, args, certainty=Certainty.INFERRED)
                else:
                    self.out.unknown(_line(node), "ecma.dynamic_call", "Indirect callable target")
        elif function.type == "member_expression":
            obj = _field(function, "object")
            method = _text(_field(function, "property"))
            if not obj or not method:
                return
            receiver = _text(obj)
            imported = self.package(receiver, scope)
            if obj.type == "this" and scope.class_name:
                self.module_call(
                    scope, method, self.symbol(f"{scope.class_name}.{method}"), node, args
                )
            elif imported and imported[0].startswith(".") and imported[1] == "*":
                self.module_call(scope, method, (imported[0], method), node, args)
            elif (target := scope.callable(receiver)) and self.out.nodes[
                target
            ].node_type == "class":
                qualified = self.out.nodes[target].metadata["qualified_name"]
                self.module_call(scope, method, self.symbol(f"{qualified}.{method}"), node, args)
            elif value := scope.lookup(receiver, node.start_byte):
                constructor = (
                    _text(_field(value, "constructor")) if value.type == "new_expression" else ""
                )
                imported_class = self.package(constructor, scope) if constructor else None
                if (
                    imported_class
                    and imported_class[0].startswith(".")
                    and imported_class[1] != "*"
                ):
                    self.module_call(
                        scope, method, (imported_class[0], method), node, args,
                        certainty=Certainty.INFERRED, exported_receiver=imported_class[1],
                    )
                elif constructor and (target := scope.callable(constructor)):
                    qualified = self.out.nodes[target].metadata["qualified_name"]
                    self.module_call(
                        scope, method, self.symbol(f"{qualified}.{method}"), node, args,
                        certainty=Certainty.INFERRED,
                    )
                else:
                    self.out.unknown(
                        _line(node), "ecma.dynamic_call", "Receiver type is unresolved"
                    )

    def analyze(self) -> AdapterResult:
        self.collect()
        pending = [self.tree.root_node]
        while pending:
            node = pending.pop()
            if (scope := self.node_scopes.get(node.id)) is None or node.type == "ERROR":
                continue
            if node.type in {"call_expression", "new_expression"}:
                self.call(node, scope)
            elif node.type == "member_expression":
                self.response_property(node, scope)
            elif node.type == "subscript_expression":
                key = _field(node, "index")
                if _literal(key) is None and (not key or key.type != "number"):
                    self.out.unknown(_line(node), "ecma.dynamic_property", "Computed property key")
            elif node.type == "decorator" and (table := self.entity_tables.get(scope.class_name)):
                self.column(node, scope, table)
            pending.extend(reversed(_children(node)))
        if self.tree.root_node.has_error and not any(
            b.evidence[0].rule_id == "ecma.syntax" for b in self.out.boundaries
        ):
            self.out.unknown(1, "ecma.syntax", "Parser found invalid or incomplete syntax")
        return self.out.result()


def analyze_ecmascript(source: str, file: str) -> AdapterResult:
    suffix = PurePosixPath(file).suffix.lower()
    language = "javascript" if suffix in _JS_SUFFIXES else "typescript"
    return _Scanner(source, file, language).analyze()
