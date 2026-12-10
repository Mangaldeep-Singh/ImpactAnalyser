"""Extract OpenAPI 3 operation and schema observations without fetching references."""

import json
import re
from urllib.parse import quote

import yaml

from impactanalyser.core.identifiers import api_operation_id
from impactanalyser.core.models import AdapterResult
from impactanalyser.core.observations import Observations

_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def analyze_openapi(source: str, file: str) -> AdapterResult:
    out = Observations("openapi", file, source)
    try:
        if file.lower().endswith(".json"):
            json.loads(source)
        doc = yaml.compose(source, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError, ValueError) as exc:
        line = (
            exc.lineno
            if isinstance(exc, json.JSONDecodeError)
            else getattr(getattr(exc, "problem_mark", None), "line", 0) + 1
        )
        out.unknown(line, "openapi.syntax", "Invalid YAML or JSON")
        return out.result()
    if not isinstance(doc, yaml.MappingNode):
        out.unknown(1, "openapi.document", "Expected an OpenAPI mapping")
        return out.result()
    properties = _items(doc)
    version = properties.get("openapi")
    if not isinstance(version, yaml.ScalarNode) or not re.fullmatch(r"3\.[01]\.\d+", version.value):
        out.unknown(1, "openapi.version", "Expected OpenAPI 3.0 or 3.1")
        return out.result()
    paths = properties.get("paths")
    components = _items(properties.get("components"))
    schemas = _items(components.get("schemas"))
    if paths is not None and not isinstance(paths, yaml.MappingNode):
        out.unknown(paths.start_mark.line + 1, "openapi.paths", "Paths must be a mapping")
    if paths is None and not components and "webhooks" not in properties:
        out.unknown(1, "openapi.paths", "Missing paths, components or webhooks")
    for path, item in _items(paths).items():
        if not path.startswith("/") or not isinstance(item, yaml.MappingNode):
            out.unknown(item.start_mark.line + 1, "openapi.path_item", "Invalid path item")
            continue
        for key, operation in item.value:
            if not isinstance(key, yaml.ScalarNode):
                out.unknown(key.start_mark.line + 1, "openapi.operation_key", "Invalid path key")
                continue
            verb = key.value
            line = key.start_mark.line + 1
            if verb not in _METHODS:
                if verb == "$ref":
                    out.unknown(line, "openapi.path_ref", "Path references are not expanded")
                continue
            if not path.startswith("/") or not isinstance(operation, yaml.MappingNode):
                out.unknown(line, "openapi.operation", "Invalid operation path or body")
                continue
            owner = out.node(
                api_operation_id(verb, path),
                f"{verb.upper()} {path}",
                "operation",
                line,
                "openapi.operation",
                response_schemas=_response_schemas(operation),
            )
            _references(out, owner, operation)
    for name, schema in schemas.items():
        line = schema.start_mark.line + 1
        owner = out.node(
            "api://schema/" + quote(name, safe=""), name, "api_schema", line, "openapi.schema"
        )
        for prop, value in _items(_items(schema).get("properties")).items():
            prop_line = value.start_mark.line + 1
            property_id = out.node(
                f"{owner}/property/{quote(prop, safe='')}",
                prop,
                "api_property",
                prop_line,
                "openapi.property",
            )
            out.link(owner, property_id, "contains", prop_line, "openapi.property")
            _references(out, property_id, value)
        _references(out, owner, schema, skip_properties=True)
    if "webhooks" in properties:
        out.unknown(
            properties["webhooks"].start_mark.line + 1,
            "openapi.webhooks",
            "Webhook operations are not extracted",
        )
    return out.result()


def _items(node: yaml.Node | None) -> dict[str, yaml.Node]:
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {key.value: value for key, value in node.value if isinstance(key, yaml.ScalarNode)}


def _response_schemas(operation: yaml.MappingNode) -> list[str]:
    schemas = set()
    for status, response in _items(_items(operation).get("responses")).items():
        if not re.fullmatch(r"2[0-9X]{2}", status):
            continue
        for media in _items(_items(response).get("content")).values():
            ref = _items(_items(media).get("schema")).get("$ref")
            if isinstance(ref, yaml.ScalarNode) and ref.value.startswith("#/components/schemas/"):
                schemas.add(ref.value.removeprefix("#/components/schemas/"))
    return sorted(schemas)


def _references(
    out: Observations,
    owner: str,
    node: yaml.Node,
    *,
    skip_properties: bool = False,
) -> None:
    pending = [node]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for key, value in _items(current).items():
            if key == "$ref":
                line = value.start_mark.line + 1
                if isinstance(value, yaml.ScalarNode) and value.value.startswith(
                    "#/components/schemas/"
                ):
                    out.reference(owner, value.value, "api_schema", line, "openapi.ref")
                else:
                    out.unknown(line, "openapi.ref_external", "External or unsupported reference")
            elif not (skip_properties and current is node and key == "properties"):
                pending.append(value)
        if isinstance(current, yaml.SequenceNode):
            pending.extend(reversed(current.value))
