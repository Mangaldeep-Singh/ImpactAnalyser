"""Lightweight ML artifact detection shared by profiling and snapshot routing."""

import re
from pathlib import Path

_ML_KEYS = {
    "features",
    "feature_columns",
    "target",
    "model_name",
    "input_schema",
    "serving_endpoint",
    "training_script",
    "serving_script",
}
DBT_MACRO = re.compile(
    r"""\{\{\s*(ref|source)\(\s*(['"])([A-Za-z_][\w]*)\2"""
    r"""(?:\s*,\s*(['"])([A-Za-z_][\w]*)\4)?\s*\)\s*\}\}"""
)


def looks_like_ml_config(source: str) -> bool:
    keys = set(re.findall(r"""(?m)^\s*["']?([a-z_]+)["']?\s*:|["']([a-z_]+)["']\s*:""", source))
    names = {key for pair in keys for key in pair if key} & _ML_KEYS
    return bool(names & {"model_name", "serving_endpoint"} or len(names) >= 2)


def ml_family(path: Path, source: str) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".ipynb":
        return "notebook"
    if suffix == ".sql" and (DBT_MACRO.search(source) or "dbt" in path.parts[:-1]):
        return "dbt"
    if (
        suffix == ".py"
        and "FeatureView" in source
        and re.search(r"\b(?:from|import)\s+feast\b", source)
    ):
        return "feature_store"
    if suffix in {".yaml", ".yml", ".json"} and looks_like_ml_config(source):
        return "ml_config"
    return None
