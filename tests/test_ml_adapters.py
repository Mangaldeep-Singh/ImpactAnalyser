"""Exercise read-only ML observations and unified dependency resolution."""

import json
from pathlib import Path

from conftest import git

from impactanalyser.history.comparison import compare_repository
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.snapshot import read_snapshot
from impactanalyser.languages.registry import profile_repository
from impactanalyser.linking.resolver import link_adapters
from impactanalyser.scanners.ml.artifacts import analyze_config, analyze_dbt, analyze_notebook
from impactanalyser.scanners.python.adapter import analyze_python
from impactanalyser.scanners.sql.postgres import analyze_postgres


def notebook(*cells: str) -> str:
    return json.dumps({"cells": [
        {"cell_type": "code", "source": cell.splitlines(keepends=True)} for cell in cells
    ]})


def test_notebook_preserves_cells_lines_and_static_python_observations():
    observed = analyze_notebook(notebook(
        "%matplotlib inline\nimport pandas as pd\nSQL = 'SELECT tier FROM billing.merchants'\n",
        "def collect():\n    df = pd.read_sql(SQL, engine)\n    return df['tier']\n",
        "%%sql\nSELECT 1\n",
        "!pip install package\ncollect()\n",
        "def invalid(\n",
    ), "training.ipynb")
    assert {boundary.evidence[0].rule_id for boundary in observed.boundaries} == {
        "ml.notebook_magic", "ml.notebook_syntax",
    }
    assert any(ref.evidence[0].rule_id == "python.call" for ref in observed.references)
    linked = link_adapters([
        observed, analyze_postgres("CREATE TABLE billing.merchants(tier text)", "schema.sql"),
    ])
    assert any(
        edge.target_id == "pg://billing/merchants/column/tier"
        and edge.evidence[0].file == "training.ipynb#cell-1"
        and edge.evidence[0].line == 3
        and edge.certainty == "confirmed"
        for edge in linked.edges
    )
    assert any(
        edge.evidence[0].file == "training.ipynb#cell-2"
        and edge.evidence[0].line == 3
        and edge.certainty == "inferred"
        for edge in linked.edges
    )


def test_pipeline_uses_sql_provenance_and_leaves_unqualified_collisions_ambiguous():
    observed = analyze_python("""
from sklearn.compose import ColumnTransformer
FEATURE_COLUMNS = ['tier']
NUMERIC_FEATURES = compute()

def extract(spark, key):
    df = spark.sql("SELECT tier FROM billing.merchants")
    df.loc[:, ['tier']]
    df[['tier']]
    df[key]
    return df[FEATURE_COLUMNS]

def columns():
    return ColumnTransformer([('tier', object(), ['tier'])])
""", Path("pipeline.py"))
    ddl = """
CREATE TABLE billing.merchants(tier text);
CREATE TABLE archive.merchants(tier text);
"""
    linked = link_adapters([observed, analyze_postgres(ddl, "schema.sql")])
    assert any(
        edge.target_id == "pg://billing/merchants/column/tier"
        and edge.evidence[0].rule_id == "ml.selected_column"
        for edge in linked.edges
    )
    assert any(
        diagnostic.reason == "ambiguous"
        and diagnostic.reference.evidence[0].rule_id == "ml.selected_column"
        for diagnostic in linked.diagnostics
    )
    assert {boundary.evidence[0].rule_id for boundary in linked.boundaries} >= {
        "ml.dynamic_columns", "ml.dynamic_features",
    }


def test_feast_dbt_and_config_resolve_to_db_and_other_ml_symbols():
    feature = analyze_python("""
from feast import FeatureView, Field
view = FeatureView(name="tier_view", source="billing.merchants", schema=[Field(name="tier")])
""", Path("features.py"))
    upstream = analyze_dbt(
        "SELECT tier FROM {{ source('billing', 'merchants') }}", "dbt/base.sql",
    )
    downstream = analyze_dbt(
        "-- {{ ref('fake_model') }}\nSELECT tier FROM {{ ref('base') }}", "dbt/mart.sql"
    )
    assert [
        ref.symbol for ref in downstream.references if "dbt_ref" in ref.evidence[0].rule_id
    ] == ["base"]
    config = analyze_config(
        "model_name: risk\nfeatures: [tier]\nfeature_view: tier_view\n", "risk.yaml",
    )
    linked = link_adapters([
        feature, upstream, downstream, config,
        analyze_postgres("CREATE TABLE billing.merchants(tier text)", "schema.sql"),
    ])
    for rule_id, target in [
        ("ml.database_source", "pg://billing/merchants/column/tier"),
        ("postgres.column_ref", "pg://billing/merchants/column/tier"),
        ("ml.dbt_ref", "ml://dbt-model/dbt%2Fbase.sql"),
        ("ml.config_feature", "ml://feature/tier_view/tier"),
        ("ml.config_feature_view", "ml://feature-view/tier_view"),
    ]:
        assert any(
            edge.evidence[0].rule_id == rule_id and edge.target_id == target
            for edge in linked.edges
        )


def test_snapshot_isolates_malformed_notebook_and_profiles_ml_families(repository):
    repo, _, _ = repository
    sources = {
        "training.ipynb": notebook('spark.sql("SELECT tier FROM billing.merchants")'),
        "broken.ipynb": "{",
        "risk.yaml": "model_name: risk\nfeatures: [tier]",
        "ordinary.yaml": "build:\n  target: production\n  features: [minify, bundle]",
        "features.py": "from feast import FeatureView\nFeatureView(name='test', schema=[])",
        "dbt/base.sql": "SELECT tier FROM {{ source('billing', 'merchants') }}",
        "schema.sql": "CREATE TABLE billing.merchants(tier text, id int);",
    }
    for file, source in sources.items():
        path = repo / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add ML artifacts")
    git(repo, "tag", "ml-base")
    profiled = profile_repository(repo)
    counts = {row.key: row.file_count for row in profiled.supported_languages}
    assert counts == {
        "notebook": 2, "ml_config": 1, "feature_store": 1, "dbt": 1, "postgresql": 1,
    }
    reader = GitReader(repo)
    snapshot = read_snapshot(reader, profiled.commit_sha)
    assert [item.path for item in snapshot.parse_failures] == ["broken.ipynb"]
    assert any(item.rule_id == "ml.notebook_parse" for item in snapshot.diagnostics)
    assert "ordinary.yaml" not in snapshot.sources
    (repo / "schema.sql").write_text("CREATE TABLE billing.merchants(id int);", encoding="utf-8")
    git(repo, "add", "schema.sql")
    git(repo, "commit", "-m", "remove tier")
    report = compare_repository(reader, "ml-base", "HEAD")
    target = "pg://billing/merchants/column/tier"
    consumers = {item.consumer_id for item in report.findings if item.target_id == target}
    assert any("notebook" in item for item in consumers)
    assert "ml://dbt-model/dbt%2Fbase.sql" in consumers


def test_ml_sql_uses_active_import_scope():
    result = analyze_python(
        "import pandas as pd\n"
        "def shadowed(pd):\n    return pd.read_sql('SELECT tier FROM billing.merchants', None)\n"
        "def trusted():\n    return pd.read_sql('SELECT tier FROM billing.merchants', None)\n",
        Path("features.py"),
    )
    linked = link_adapters([
        result, analyze_postgres("CREATE TABLE billing.merchants(tier text)", "schema.sql"),
    ])
    assert {
        edge.source_id for edge in linked.edges
        if edge.source_id.startswith("py://") and edge.target_id.endswith("/column/tier")
    } == {"py://features:trusted"}
