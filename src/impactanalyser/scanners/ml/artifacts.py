"""Static ML notebook and document adapters."""

import ast
import json
import re
from pathlib import Path, PurePosixPath

import yaml

from impactanalyser.core.identifiers import ml_symbol_id
from impactanalyser.core.models import AdapterResult, EvidenceRecord
from impactanalyser.core.observations import Observations
from impactanalyser.scanners.ml.detection import DBT_MACRO, dbt_code
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


def analyze_notebook(source: str, name: str) -> AdapterResult:
    """Map static Python observations back to one-based notebook cells and lines."""
    document = json.loads(source)
    if not isinstance(document, dict) or not isinstance(document.get("cells"), list):
        raise ValueError("Notebook must contain a cells list")
    notes = Observations("notebook", name, "")
    combined: list[str] = []
    locations: list[tuple[int, int, str]] = []
    for number, cell in enumerate(document["cells"], 1):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        body = cell.get("source")
        if isinstance(body, list) and all(isinstance(item, str) for item in body):
            body = "".join(body)
        if not isinstance(body, str):
            notes.file, notes.lines = f"{name}#cell-{number}", []
            notes.unknown(1, "ml.notebook_cell", "Code cell source is not text")
            continue
        lines = body.splitlines()
        notes.file, notes.lines = f"{name}#cell-{number}", lines
        cell_magic = bool(lines and lines[0].lstrip().startswith("%%"))
        cleaned = lines.copy()
        for index, line in enumerate(lines):
            if line.lstrip().startswith(("%", "!")):
                notes.unknown(index + 1, "ml.notebook_magic", "IPython commands are not executed")
                cleaned[index] = line[: len(line) - len(line.lstrip())] + "pass"
        if cell_magic:
            continue
        try:
            ast.parse("\n".join(cleaned))
        except (SyntaxError, RecursionError, ValueError) as exc:
            line_number = exc.lineno if isinstance(exc, SyntaxError) else None
            notes.unknown(line_number or 1, "ml.notebook_syntax", "Code cell could not be parsed")
            continue
        combined.extend(cleaned)
        locations.extend((number, index, line) for index, line in enumerate(lines, 1))
        combined.append("")
        locations.append((number, len(lines) + 1, ""))

    if not locations:
        return notes.result()
    path = Path(name)
    synthetic = path.with_name(f"__notebook__{path.stem}.py")
    result = analyze_python("\n".join(combined), synthetic)

    def remap(evidence: list[EvidenceRecord]) -> list[EvidenceRecord]:
        mapped = []
        for item in evidence:
            cell, line, snippet = locations[(item.line or 1) - 1]
            mapped.append(
                item.model_copy(
                    update={
                        "file": f"{name}#cell-{cell}",
                        "line": line,
                        "snippet": snippet[:500],
                        "adapter": "notebook",
                    }
                )
            )
        return mapped

    return AdapterResult(
        nodes=[
            node.model_copy(
                update={
                    "source_file": name,
                    "source_line": remap(node.evidence)[0].line,
                    "evidence": remap(node.evidence),
                    "metadata": {**node.metadata, "layer": "ml", "language": "notebook"},
                }
            )
            for node in result.nodes
        ],
        edges=[item.model_copy(update={"evidence": remap(item.evidence)}) for item in result.edges],
        references=[
            item.model_copy(update={"evidence": remap(item.evidence)}) for item in result.references
        ],
        boundaries=[
            *notes.boundaries,
            *(
                item.model_copy(update={"evidence": remap(item.evidence)})
                for item in result.boundaries
            ),
        ],
    )


def analyze_config(source: str, name: str) -> AdapterResult:
    out = Observations("ml_config", name, source)
    try:
        root = yaml.compose(source, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        out.unknown(1, "ml.config_syntax", "ML config could not be parsed")
        return out.result()
    if not isinstance(root, yaml.MappingNode):
        out.unknown(1, "ml.config_shape", "ML config must be a mapping")
        return out.result()
    items = {key.value: value for key, value in root.value if isinstance(key, yaml.ScalarNode)}
    keys = (
        "model_name",
        "training_script",
        "serving_script",
        "serving_endpoint",
        "feature_view",
        "target",
    )
    metadata = {
        key: value.value
        for key in keys
        if isinstance(value := items.get(key), yaml.ScalarNode)
        and value.tag == "tag:yaml.org,2002:str"
    }
    owner = out.node(
        ml_symbol_id("config", name),
        metadata.get("model_name", Path(name).stem),
        "ml_config",
        root.start_mark.line + 1,
        "ml.config",
        **metadata,
    )
    features: list[str] = []
    for key in ("features", "feature_columns", "input_schema"):
        value = items.get(key)
        if value is None:
            continue
        if isinstance(value, yaml.SequenceNode):
            entries = value.value
        elif key == "input_schema" and isinstance(value, yaml.MappingNode):
            entries = [item for item, _ in value.value]
        else:
            out.unknown(value.start_mark.line + 1, "ml.config_features", "Unsupported feature list")
            continue
        for entry in entries:
            if isinstance(entry, yaml.ScalarNode) and entry.tag == "tag:yaml.org,2002:str":
                features.append(entry.value)
                view = metadata.get("feature_view")
                out.reference(
                    owner,
                    entry.value,
                    "ml_column",
                    entry.start_mark.line + 1,
                    "ml.config_feature",
                    qualifier=view,
                )
            else:
                out.unknown(entry.start_mark.line + 1, "ml.config_features", "Unsupported feature")
    out.nodes[owner].metadata["features"] = features
    for key in ("training_script", "serving_script", "serving_endpoint", "feature_view"):
        if target := metadata.get(key):
            out.reference(
                owner, target, f"ml_{key}", items[key].start_mark.line + 1, "ml.config_" + key
            )
    return out.result()


def analyze_dbt(source: str, name: str) -> AdapterResult:
    out = Observations("dbt", name, source)
    model = PurePosixPath(name).stem
    owner = out.node(ml_symbol_id("dbt-model", name), model, "ml_dbt_model", 1, "ml.dbt_model")

    def replace(match: re.Match[str]) -> str:
        operation, _, first, _, second = match.groups()
        line = source.count("\n", 0, match.start()) + 1
        if operation == "ref" and second is None:
            out.reference(owner, first, "ml_dbt_model", line, "ml.dbt_ref")
            replacement = f"impactanalyser_dbt.{first}"
        elif operation == "source" and second is not None:
            replacement = f"{first}.{second}"
        else:
            out.unknown(line, "ml.dbt_template", "Unsupported dbt macro arguments")
            replacement = "impactanalyser_dbt.unresolved"
        return replacement + "\n" * match[0].count("\n")

    code = dbt_code(source)
    chunks: list[str] = []
    offset = 0
    for match in DBT_MACRO.finditer(code):
        chunks.extend((source[offset:match.start()], replace(match)))
        offset = match.end()
    expanded = "".join((*chunks, source[offset:]))
    template = re.search(r"\{[{%#]", dbt_code(expanded))
    if template:
        out.unknown(
            expanded.count("\n", 0, template.start()) + 1,
            "ml.dbt_template",
            "Unsupported dbt template prevents SQL analysis",
        )
        return out.result()
    sql = analyze_postgres(expanded, name)
    for ref in sql.references:
        evidence = ref.evidence[0]
        line = evidence.line or 1
        if (ref.namespace_hint or "").startswith("pg://impactanalyser_dbt/"):
            continue
        out.references.append(
            ref.model_copy(
                update={
                    "source_id": owner,
                    "evidence": out.evidence(line, evidence.rule_id, ref.certainty),
                }
            )
        )
    for boundary in sql.boundaries:
        evidence = boundary.evidence[0]
        out.unknown(evidence.line or 1, evidence.rule_id, boundary.reason)
    return out.result()
