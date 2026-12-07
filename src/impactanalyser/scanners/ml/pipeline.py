"""Static observations for Python feature and DataFrame pipelines."""

import ast
import re

from impactanalyser.core.identifiers import ml_symbol_id
from impactanalyser.core.observations import Observations

_LOADS = {
    "pandas.read_sql",
    "pandas.read_sql_query",
    "polars.read_database",
    "spark.sql",
}
_FEATURE_LIST = re.compile(r"^(?:[A-Z_]*FEATURE_COLUMNS|[A-Z_]*FEATURES)$")
_FRAME = re.compile(r"^(?:df|dataframe|frame|features|[a-z_]+_df)$")


def dotted(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (prefix := dotted(node.value)):
        return f"{prefix}.{node.attr}"
    return ""


def literal(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def columns(node: ast.AST | None) -> list[str] | None:
    if isinstance(node, (ast.Tuple, ast.List)):
        values = [literal(item) for item in node.elts]
        if all(item is not None for item in values):
            return [item for item in values if item is not None]
    return None


def canonical_name(node: ast.AST, aliases: dict[str, str]) -> str:
    name = dotted(node)
    first, _, tail = name.partition(".")
    return ".".join(part for part in (aliases.get(first, first), tail) if part)


def ml_aliases(body: list[ast.stmt], bindings: dict[str, int]) -> dict[str, str]:
    aliases = {}
    for node in body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return {name: target for name, target in aliases.items() if bindings.get(name) == 1}


def sql_load(node: ast.Call, aliases: dict[str, str]) -> bool:
    name = canonical_name(node.func, aliases)
    return name == "spark.sql" or (
        name in _LOADS and dotted(node.func).partition(".")[0] in aliases
    )


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((item.value for item in call.keywords if item.arg == name), None)


def _feast(
    call: ast.Call, scope: str, out: Observations, aliases: dict[str, str],
    bindings: dict[str, ast.expr],
) -> None:
    name = literal(_keyword(call, "name"))
    if not name:
        out.unknown(call.lineno, "ml.feature_view_dynamic", "Feature view name is not static")
        return
    view = out.node(
        ml_symbol_id("feature-view", name), name, "ml_feature_view", call.lineno, "ml.feature_view"
    )
    out.link(scope, view, "uses_feature_view", call.lineno, "ml.feature_view")
    raw_source = _keyword(call, "source")
    if isinstance(raw_source, ast.Name):
        assigned = bindings.get(raw_source.id)
        if assigned is not None and assigned.lineno < raw_source.lineno:
            raw_source = assigned
    table = literal(raw_source)
    if isinstance(raw_source, ast.Call):
        table = literal(_keyword(raw_source, "table"))
    if table:
        out.reference(view, table, "table", call.lineno, "ml.database_source")
    elif raw_source is not None:
        out.unknown(
            call.lineno, "ml.feature_source_dynamic", "Feature source needs static SQL name"
        )
    schema = _keyword(call, "schema")
    if not isinstance(schema, (ast.List, ast.Tuple)):
        out.unknown(call.lineno, "ml.feature_schema_dynamic", "Feature schema is not a static list")
        return
    for field in schema.elts:
        feature = None
        if isinstance(field, ast.Call) and canonical_name(field.func, aliases).startswith("feast."):
            feature = literal(_keyword(field, "name"))
        if not feature:
            out.unknown(field.lineno, "ml.feature_dynamic", "Feature name is not static")
            continue
        field_id = out.node(
            ml_symbol_id("feature", name, feature),
            feature,
            "ml_feature",
            field.lineno,
            "ml.feature",
            feature_view=name,
        )
        out.link(view, field_id, "uses_feature", field.lineno, "ml.feature")
        if table:
            out.reference(
                field_id, f"{table}.{feature}", "column", field.lineno, "ml.database_source"
            )


def _selected(
    node: ast.Subscript, aliases: dict[str, str], bindings: dict[str, ast.expr],
) -> tuple[ast.AST, int | None] | None:
    target: ast.AST = node.value
    selection = node.slice
    if (
        isinstance(target, ast.Attribute)
        and target.attr == "loc"
        and isinstance(node.slice, ast.Tuple)
        and len(node.slice.elts) == 2
    ):
        target, selection = target.value, node.slice.elts[1]
    source = bindings.get(target.id) if isinstance(target, ast.Name) else target
    if isinstance(source, ast.Call) and source.lineno <= node.lineno:
        if sql_load(source, aliases):
            return selection, source.lineno
        if canonical_name(source.func, aliases) in {"pandas.DataFrame", "polars.DataFrame"}:
            return selection, None
    if _FRAME.fullmatch(dotted(target)):
        return selection, None
    return None


def _observe_selection(
    selection: ast.AST,
    scope: str,
    out: Observations,
    aliases: dict[str, str],
    line: int,
    sql_call_line: int | None = None,
) -> None:
    if isinstance(selection, ast.Name) and _FEATURE_LIST.fullmatch(selection.id):
        qualified = aliases.get(selection.id, selection.id)
        out.reference(scope, qualified, "ml_feature_list", line, "ml.uses_feature_list")
        return
    names = columns(selection)
    if names is None and (name := literal(selection)) is not None:
        names = [name]
    if names is None:
        if not isinstance(selection, ast.Slice):
            out.unknown(line, "ml.dynamic_columns", "DataFrame feature columns are not static")
        return
    for name in names:
        out.reference(
            scope, name, "ml_column", line, "ml.selected_column",
            metadata={"sql_call_line": sql_call_line} if sql_call_line is not None else None,
        )


def observe_pipeline(
    node: ast.AST,
    scope: str,
    out: Observations,
    aliases: dict[str, str],
    module: str,
    bindings: dict[str, ast.expr],
) -> None:
    if isinstance(node, ast.Subscript) and (selected := _selected(node, aliases, bindings)):
        selection, sql_call_line = selected
        _observe_selection(selection, scope, out, aliases, node.lineno, sql_call_line)
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if not isinstance(target, ast.Name) or not _FEATURE_LIST.fullmatch(target.id):
                continue
            names = columns(node.value)
            if names is None:
                out.unknown(node.lineno, "ml.dynamic_features", "Feature list is not static")
                continue
            identity = out.node(
                ml_symbol_id("feature-list", scope, target.id),
                target.id,
                "ml_feature_list",
                node.lineno,
                "ml.feature_list",
                module=module,
                features=names,
            )
            out.link(scope, identity, "uses_feature_list", node.lineno, "ml.feature_list")
            for name in names:
                out.reference(identity, name, "ml_column", node.lineno, "ml.list_column")
    if isinstance(node, ast.Call):
        name = canonical_name(node.func, aliases)
        if dotted(node.func).partition(".")[0] not in aliases:
            return
        if name in {"feast.FeatureView", "feast.feature_view.FeatureView"}:
            _feast(node, scope, out, aliases, bindings)
        if name in {
            "sklearn.compose.ColumnTransformer",
            "sklearn.compose._column_transformer.ColumnTransformer",
        }:
            transforms = node.args[0] if node.args else _keyword(node, "transformers")
            if not isinstance(transforms, (ast.Tuple, ast.List)):
                out.unknown(
                    node.lineno, "ml.dynamic_features", "ColumnTransformer list is not static"
                )
                return
            for transform in transforms.elts:
                if isinstance(transform, (ast.Tuple, ast.List)) and len(transform.elts) == 3:
                    _observe_selection(transform.elts[2], scope, out, aliases, transform.lineno)
                else:
                    out.unknown(
                        transform.lineno, "ml.dynamic_features", "Invalid transformer tuple"
                    )
