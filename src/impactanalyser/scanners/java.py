"""Read Java and Spring dependencies from a tree-sitter syntax tree."""

import json
import re
from collections import Counter
from collections.abc import Iterator
from hashlib import sha256
from textwrap import dedent

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from impactanalyser.core.identifiers import api_operation_id, java_symbol_id
from impactanalyser.core.models import AdapterResult, Certainty
from impactanalyser.core.observations import Observations
from impactanalyser.core.positional_signature import PositionalParameter, PositionalSignature

_LANGUAGE = Language(tree_sitter_java.language())
_TYPES = {"class_declaration", "interface_declaration", "record_declaration", "enum_declaration"}
_METHODS = {"method_declaration", "constructor_declaration"}
_ANNOTATIONS = {"annotation", "marker_annotation"}
_JAVA_ID = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")
_ROUTE = {
    method.title() + "Mapping": method
    for method in (
        "GET",
        "POST",
        "PUT",
        "DELETE",
        "PATCH",
    )
}
_JDBC = {"JdbcTemplate", "NamedParameterJdbcTemplate", "JdbcClient", "Connection", "Statement"}
_SQL_CALL = {
    "query",
    "queryForObject",
    "queryForList",
    "update",
    "execute",
    "executeQuery",
    "executeUpdate",
    "prepareStatement",
    "createNativeQuery",
}
_REFLECTION = {"forName", "invoke", "getMethod", "getDeclaredMethod", "getDeclaredField"}
_PRIMITIVES = {"boolean", "byte", "short", "int", "long", "float", "double", "char", "void"}


def _text(node: Node | None) -> str:
    return (node.text or b"").decode() if node is not None else ""


def _field(node: Node, name: str) -> Node | None:
    return node.child_by_field_name(name)


def _children(node: Node | None) -> list[Node]:
    return node.named_children if node is not None else []


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _walk(node: Node | None, *, named: bool = True) -> Iterator[Node]:
    stack = [node] if node is not None else []
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children if named else current.children))


def _annotations(node: Node) -> list[Node]:
    modifiers = next((child for child in node.named_children if child.type == "modifiers"), None)
    return [child for child in _children(modifiers) if child.type in _ANNOTATIONS]


def _annotation_name(node: Node) -> str:
    return _text(_field(node, "name")).rsplit(".", 1)[-1]


def _arguments(annotation: Node) -> dict[str, Node]:
    values = {}
    for node in _children(_field(annotation, "arguments")):
        if node.type == "element_value_pair":
            if (value := _field(node, "value")) is not None:
                values[_text(_field(node, "key"))] = value
        elif node.type not in {"line_comment", "block_comment"}:
            values["value"] = node
    return values


def _literal(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "element_value_array_initializer" and len(node.named_children) == 1:
        return _literal(node.named_children[0])
    if node.type != "string_literal":
        return None
    raw = _text(node)
    if raw.startswith('"""') and raw.endswith('"""'):
        body = dedent(raw[3:-3].lstrip("\r\n"))
        return body if "\\" not in body else None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, str) else None


def _digest(node: Node | None) -> str | None:
    if node is None:
        return None
    tokens = (
        _text(child)
        for child in _walk(node, named=False)
        if not child.child_count and child.type not in {"line_comment", "block_comment"}
    )
    return sha256("\0".join(tokens).encode()).hexdigest()


def _type_name(raw: str) -> str:
    # Type parameters are erased for method identity. Keep array dimensions.
    output = []
    depth = 0
    for character in raw:
        if character == "<":
            depth += 1
        elif character == ">":
            depth -= 1
        elif depth == 0 and not character.isspace():
            output.append(character)
    return "".join(output)


class _Java:
    def __init__(self, source: str, file: str) -> None:
        self.program = Parser(_LANGUAGE).parse(source.encode()).root_node
        self.out = Observations("java", file, source)
        self.package = ""
        self.imports: dict[str, str] = {}
        self.static_imports: dict[str, str] = {}
        self.import_lines: dict[str, int] = {}
        for child in self.program.named_children:
            if child.type == "package_declaration":
                self.package = _text(next(iter(child.named_children), None))
            elif child.type == "import_declaration":
                match = re.fullmatch(r"import\s+(static\s+)?([\w.$]+(?:\.\*)?)\s*;", _text(child))
                if match and not match[2].endswith(".*"):
                    imports = self.static_imports if match[1] else self.imports
                    imports[match[2].rsplit(".", 1)[-1]] = match[2]
                    self.import_lines[match[2]] = _line(child)
                elif match:
                    self.out.unknown(
                        _line(child), "java.wildcard_import", "Wildcard imports need a classpath"
                    )

    def qualified_type(self, raw: str) -> str:
        name = _type_name(raw)
        base = name.removesuffix("[]" * (name.count("[]")))
        dimensions = name[len(base) :]
        if not _JAVA_ID.fullmatch(base):
            return name
        if base in _PRIMITIVES or "." in base:
            return name
        known = self.imports.get(base)
        if known:
            return known + dimensions
        if base in {
            "Object",
            "String",
            "Boolean",
            "Byte",
            "Short",
            "Integer",
            "Long",
            "Float",
            "Double",
            "Character",
            "Class",
            "StringBuilder",
            "Number",
        }:
            return "java.lang." + name
        return f"{self.package}.{name}" if self.package else name

    def parameters(self, node: Node) -> tuple[PositionalParameter, ...]:
        parameters = []
        for value in _children(_field(node, "parameters")):
            if value.type not in {"formal_parameter", "spread_parameter"}:
                continue
            spread = value.type == "spread_parameter"
            declarator = next(
                (item for item in value.named_children if item.type == "variable_declarator"), None
            )
            type_node = _field(value, "type")
            if spread and type_node is None:
                type_node = next(
                    (
                        item
                        for item in value.named_children
                        if item.type not in {"modifiers", "variable_declarator"}
                    ),
                    None,
                )
            name_node = _field(value, "name")
            if declarator is not None:
                name_node = _field(declarator, "name")
            raw_type = _text(type_node) + _text(_field(value, "dimensions"))
            parameters.append(
                PositionalParameter(
                    name=_text(name_node),
                    rest=spread,
                    type=self.qualified_type(raw_type),
                )
            )
        return tuple(parameters)

    def _route(self, annotations: list[Node], prefix: str, owner: str) -> None:
        for annotation in annotations:
            kind = _annotation_name(annotation)
            if kind not in _ROUTE and kind != "RequestMapping":
                continue
            values = _arguments(annotation)
            path_node = values.get("path", values.get("value"))
            path = _literal(path_node) if path_node is not None else ""
            method = _ROUTE.get(kind, _text(values.get("method")).rsplit(".", 1)[-1])
            if path is None or method not in set(_ROUTE.values()) | {"HEAD", "OPTIONS", "TRACE"}:
                self.out.unknown(
                    _line(annotation),
                    "java.dynamic_route",
                    "Spring mapping is not statically singular",
                )
                continue
            endpoint = "/" + "/".join(
                piece.strip("/") for piece in (prefix, path) if piece.strip("/")
            )
            operation = self.out.node(
                api_operation_id(method, endpoint),
                endpoint,
                "operation",
                _line(annotation),
                "java.spring_route",
                java_provider=True,
            )
            self.out.link(
                operation, owner, "implemented_by", _line(annotation), "java.spring_handler"
            )

    def _table(self, annotations: list[Node], owner: str) -> str | None:
        table = next((item for item in annotations if _annotation_name(item) == "Table"), None)
        if table is None:
            return None
        args = _arguments(table)
        name, schema = _literal(args.get("name")), _literal(args.get("schema"))
        if not name or (args.get("schema") is not None and schema is None):
            self.out.unknown(_line(table), "java.dynamic_table", "JPA table name is not static")
            return None
        qualified = f"{schema}.{name}" if schema else name
        self.out.reference(owner, qualified, "table", _line(table), "java.orm_table")
        return qualified

    def _columns(self, annotations: list[Node], owner: str, table: str | None) -> None:
        if table is None:
            return
        for annotation in annotations:
            if _annotation_name(annotation) not in {"Column", "JoinColumn"}:
                continue
            name = _literal(_arguments(annotation).get("name"))
            if name:
                self.out.reference(
                    owner, f"{table}.{name}", "column", _line(annotation), "java.orm_column"
                )
            else:
                self.out.unknown(
                    _line(annotation), "java.dynamic_column", "JPA column name is not static"
                )

    def sql(self, owner: str, query: Node | None, at: Node, constants: dict[str, str]) -> None:
        sql = _literal(query)
        if sql is None and query is not None and query.type in {"identifier", "field_access"}:
            sql = constants.get(_text(query))
        if sql is None:
            self.out.unknown(_line(at), "java.dynamic_sql", "Java SQL text is not static")
            return
        # JPA positional binds look like ?1. The existing static SQL parser uses placeholders.
        sql = re.sub(
            r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\n]*|/\*[\s\S]*?\*/|(?<![\w?])\?\d+\b",
            lambda token: "?" if token[0].startswith("?") else token[0],
            sql,
        )
        self.out.reference(
            owner,
            sql,
            "sql_statement",
            _line(at),
            "java.embedded_sql",
            metadata={"write_context": True},
        )

    def _queries(self, annotations: list[Node], owner: str, constants: dict[str, str]) -> None:
        for annotation in annotations:
            if _annotation_name(annotation) != "Query":
                continue
            args = _arguments(annotation)
            query = args.get("value")
            sql = _literal(query) or constants.get(_text(query))
            native = _text(args.get("nativeQuery")) == "true"
            # An unqualified entity in JPQL can otherwise bind a same-named physical table.
            if not native and sql is not None:
                self.out.unknown(
                    _line(annotation), "java.jpql", "JPQL entity binding is unresolved"
                )
            else:
                self.sql(owner, query, annotation, constants)

    def _receiver(self, name: str, enclosing: str, bindings: dict[str, str]) -> str:
        if not name or name == "this":
            return enclosing
        if name == "super":
            return ""
        if name in bindings:
            return bindings[name]
        if _JAVA_ID.fullmatch(name) and name.rsplit(".", 1)[-1][:1].isupper():
            return self.qualified_type(name)
        return ""

    def _arg_type(self, node: Node, bindings: dict[str, str]) -> str | None:
        value = _text(node)
        if value in {"true", "false"}:
            return "boolean"
        if value == "null":
            return "null"
        if node.type == "string_literal":
            return "java.lang.String"
        if node.type == "character_literal":
            return "char"
        if node.type.endswith("integer_literal"):
            return "long" if value.lower().endswith("l") else "int"
        if node.type.endswith("floating_point_literal"):
            return "float" if value.lower().endswith("f") else "double"
        if node.type in {"object_creation_expression", "cast_expression"}:
            return self.qualified_type(_text(_field(node, "type")))
        return bindings.get(value)

    def _call(
        self,
        node: Node,
        owner: str,
        enclosing: str,
        bindings: dict[str, str],
        constants: dict[str, str],
    ) -> None:
        name = _text(_field(node, "name"))
        receiver = _text(_field(node, "object"))
        args = [
            arg for arg in _children(_field(node, "arguments")) if not arg.type.endswith("comment")
        ]
        if name in _REFLECTION and receiver:
            self.out.unknown(_line(node), "java.reflection", "Reflective dispatch is unresolved")
            return
        receiver_node = _field(node, "object")
        qualified = (
            self.qualified_type(_text(_field(receiver_node, "type")))
            if receiver_node is not None and receiver_node.type == "object_creation_expression"
            else self._receiver(receiver, enclosing, bindings)
        )
        if not receiver and name in self.static_imports:
            qualified = self.static_imports[name].rsplit(".", 1)[0]
        if (
            qualified.rsplit(".", 1)[-1] in _JDBC
            and name in _SQL_CALL
            or qualified.rsplit(".", 1)[-1] == "EntityManager"
            and name == "createNativeQuery"
        ):
            self.sql(owner, args[0] if args else None, node, constants)
            return
        if not qualified:
            self.out.unknown(_line(node), "java.dynamic_call", "Java receiver type is unresolved")
            return
        argument_types = [self._arg_type(arg, bindings) for arg in args]
        certainty = Certainty.CONFIRMED if all(argument_types) else Certainty.INFERRED
        self.out.reference(
            owner,
            java_symbol_id(qualified, name),
            "java_callable",
            _line(node),
            "java.call",
            certainty=certainty,
            metadata={
                "java_dispatch": True,
                "java_call_offset": node.start_byte,
                "call_shape": {
                    "positional_count": len(args),
                    "argument_types": argument_types,
                },
            },
        )

    def _body(
        self,
        body: Node | None,
        owner: str,
        enclosing: str,
        fields: dict[str, str],
        parameters: tuple[PositionalParameter, ...],
        constants: dict[str, str],
    ) -> None:
        bindings = {**fields, **{p.name: p.type or "" for p in parameters}}
        bindings.update({f"this.{name}": value for name, value in fields.items()})
        parameter_names = {parameter.name for parameter in parameters}
        visible_constants = {
            **{name: value for name, value in constants.items() if name not in parameter_names},
            **{f"this.{name}": value for name, value in constants.items()},
        }
        stack = [(body, bindings, visible_constants)] if body else []
        while stack:
            child, bindings, local_constants = stack.pop()
            if child.type in _TYPES or child.type == "class_body":
                self.out.unknown(_line(child), "java.local_class", "Local classes are unresolved")
                continue
            if child.type in {
                "catch_clause",
                "lambda_expression",
                "enhanced_for_statement",
                "resource_specification",
            }:
                self.out.unknown(
                    _line(child), "java.local_scope", "Nested binding scope is unresolved"
                )
                continue
            if child.type in {"block", "for_statement", "switch_block"}:
                bindings, local_constants = bindings.copy(), local_constants.copy()
            if child.type == "local_variable_declaration":
                declared = self._locals(child)
                bindings.update(declared)
                for name in declared:
                    local_constants.pop(name, None)
                modifiers = next(
                    (sub for sub in child.named_children if sub.type == "modifiers"), None
                )
                if "final" in _text(modifiers).split():
                    for variable in child.named_children:
                        if variable.type == "variable_declarator":
                            value = _literal(_field(variable, "value"))
                            if value is not None:
                                local_constants[_text(_field(variable, "name"))] = value
            if child.type == "method_invocation":
                self._call(child, owner, enclosing, bindings, local_constants)
            if child.type == "method_reference":
                self.out.unknown(
                    _line(child), "java.dynamic_call", "Method reference needs target type"
                )
            stack.extend(
                (item, bindings, local_constants) for item in reversed(child.named_children)
            )

    def _locals(self, child: Node) -> dict[str, str]:
        raw_type = _text(_field(child, "type"))
        declared = self.qualified_type(raw_type)
        locals_ = {}
        for variable in (
            item for item in child.named_children if item.type == "variable_declarator"
        ):
            name = _text(_field(variable, "name"))
            value = _field(variable, "value")
            inferred = (
                self.qualified_type(_text(_field(value, "type")))
                if value is not None and value.type == "object_creation_expression"
                else ""
            )
            locals_[name] = inferred if raw_type == "var" else declared
        return locals_

    def _class(self, node: Node, prefix: str) -> None:
        name = _text(_field(node, "name"))
        qualified = f"{prefix}.{name}" if prefix else name
        owner = self.out.node(
            java_symbol_id(qualified),
            name,
            "interface" if node.type == "interface_declaration" else "class",
            _line(node),
            "java.type",
            java_type=True,
        )
        for imported in self.imports.values():
            self.out.reference(
                owner,
                java_symbol_id(imported),
                "java_type",
                self.import_lines[imported],
                "java.import",
            )

        annotations = _annotations(node)
        table = self._table(annotations, owner)
        route_prefix = ""
        class_mapping = next(
            (item for item in annotations if _annotation_name(item) == "RequestMapping"), None
        )
        static_route = True
        if class_mapping is not None:
            values = _arguments(class_mapping)
            route_node = values.get("path", values.get("value"))
            candidate = _literal(route_node) if route_node is not None else ""
            if candidate is None:
                static_route = False
                self.out.unknown(
                    _line(class_mapping), "java.dynamic_route", "Spring prefix is not static"
                )
            else:
                route_prefix = candidate

        children = _children(_field(node, "body"))
        fields: dict[str, str] = {}
        constants: dict[str, str] = {}
        methods = [child for child in children if child.type in _METHODS]
        counts = Counter(_text(_field(method, "name")) for method in methods)
        for child in children:
            if child.type != "field_declaration":
                continue
            fields.update(self._locals(child))
            self._columns(_annotations(child), owner, table)
            modifiers = next((sub for sub in child.named_children if sub.type == "modifiers"), None)
            if "final" in _text(modifiers).split():
                for variable in (
                    item for item in child.named_children if item.type == "variable_declarator"
                ):
                    value = _literal(_field(variable, "value"))
                    if value is not None:
                        constants[_text(_field(variable, "name"))] = value
        for method in methods:
            method_name = _text(_field(method, "name"))
            parameters = self.parameters(method)
            descriptor = tuple((p.type or "?") + ("..." if p.rest else "") for p in parameters)
            callable_id = java_symbol_id(
                qualified, method_name, descriptor if counts[method_name] > 1 else None
            )
            body = _field(method, "body")
            callable_node = self.out.node(
                callable_id,
                method_name,
                "function",
                _line(method),
                "java.method",
                java_callable=True,
                java_owner=qualified,
                java_virtual_dispatch=node.type == "interface_declaration",
                java_descriptor=descriptor,
                positional_signature=PositionalSignature(parameters=parameters).model_dump(),
                body_digest=_digest(body),
            )
            self.out.link(owner, callable_node, "defines", _line(method), "java.defines")
            method_annotations = _annotations(method)
            self._columns(method_annotations, callable_node, table)
            self._queries(method_annotations, callable_node, constants)
            if static_route:
                self._route(method_annotations, route_prefix, callable_node)
            self._body(body, callable_node, qualified, fields, parameters, constants)
        for child in children:
            if child.type in _TYPES:
                self._class(child, qualified)

    def analyze(self) -> AdapterResult:
        if self.program.has_error:
            error = next(
                (node for node in _walk(self.program) if node.is_error or node.is_missing),
                self.program,
            )
            self.out.unknown(
                _line(error), "java.syntax", "Java source is outside the parsed grammar"
            )
            return self.out.result()
        for node in self.program.named_children:
            if node.type in _TYPES:
                self._class(node, self.package)
        return self.out.result()


def analyze_java(source: str, file: str) -> AdapterResult:
    return _Java(source, file).analyze()
