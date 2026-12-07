import pytest
from conftest import git
from pydantic import ValidationError

from impactanalyser.agents.runtime import synthesize, validate_synthesis
from impactanalyser.history.comparison import compare_repository, persist_comparison
from impactanalyser.history.git_reader import GitReader
from impactanalyser.history.index import HistoryIndex
from impactanalyser.history.models import CompareReport, ImpactFinding
from impactanalyser.migration.planning import plan_migration, verify_migration


@pytest.mark.parametrize("coordinated", [False, True])
def test_feature_contract_change_across_training_and_serving(repository, tmp_path, coordinated):
    repo, _, _ = repository
    source = 'def choose(df):\n    return df[["risk_tier", "exposure"]]\n'
    altered = source.replace('"risk_tier", ', "")
    (repo / "training.py").write_text(source, encoding="utf-8")
    serving = source.replace("return df", "selected = df") + "    return selected\n"
    (repo / "serving.py").write_text(serving, encoding="utf-8")
    (repo / "pipeline.yaml").write_text(
        "model_name: risk_score\nfeatures: [risk_tier, exposure]\n"
        "training_script: training.py\nserving_script: serving.py\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "paired feature transformations")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "training.py").write_text(altered, encoding="utf-8")
    if coordinated:
        (repo / "serving.py").write_text(
            serving.replace('"risk_tier", ', ""), encoding="utf-8"
        )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feature contract change")

    reader = GitReader(repo)
    report = compare_repository(reader, base, "HEAD")
    matches = [item for item in report.findings if item.finding_kind == "ml_training_serving_skew"]
    if coordinated:
        assert not matches
        return

    assert len(matches) == 1
    finding = matches[0]
    assert finding.certainty == "inferred"
    assert {(row.file, row.line) for row in finding.evidence} >= {
        ("training.py", 2),
        ("serving.py", 2),
    }
    with pytest.raises(ValidationError, match="certainty"):
        ImpactFinding.model_validate({**finding.model_dump(), "certainty": "confirmed"})
    synthesis = synthesize(report)
    validate_synthesis(report, synthesis)
    claims = [
        claim
        for specialist in synthesis.specialists
        for claim in specialist.claims
        if claim.finding_id == f"/findings/{report.findings.index(finding)}"
    ]
    assert claims and all(claim.certainty == "inferred" for claim in claims)
    plan = plan_migration(report, synthesis)
    assert any("backfill" in step.action.lower() for step in plan.steps)
    assert any("retrain" in step.action.lower() for step in plan.steps)
    assert any("serving" in step.rollback_trigger.lower() for step in plan.steps)
    assert any(
        check.name == "preflight.ml_lifecycle" for check in verify_migration(report, plan).checks
    )
    path = tmp_path / "ml.sqlite"
    persist_comparison(report, reader, path)
    assert HistoryIndex(path, reader).load_report(str(report.report_id), 0) == report.as_json()


@pytest.mark.parametrize("shared", [False, True])
def test_preprocessing_helper_changes_invalidate_only_affected_contracts(repository, shared):
    repo, _, _ = repository
    (repo / "training.py").write_text(
        "from preprocessing import normalize\n"
        "def train(df):\n    return normalize(df[['risk_tier']])\n",
        encoding="utf-8",
    )
    helper = "preprocessing" if shared else "serving_preprocessing"
    (repo / "serving.py").write_text(
        f"from {helper} import normalize\n"
        "def serve(df):\n    return normalize(df[['risk_tier']])\n",
        encoding="utf-8",
    )
    (repo / "preprocessing.py").write_text("def normalize(df): return df\n", encoding="utf-8")
    if not shared:
        (repo / "serving_preprocessing.py").write_text(
            "def normalize(df): return df\n", encoding="utf-8"
        )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "train and serve through identified feature contract")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "preprocessing.py").write_text(
        "def normalize(df): return df.fillna(0)\n", encoding="utf-8"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "change normalization")
    report = compare_repository(GitReader(repo), base, "HEAD")
    matches = [item for item in report.findings if item.finding_kind == "ml_training_serving_skew"]
    if shared:
        assert not matches
    else:
        assert len(matches) == 1
        assert any(row.file == "preprocessing.py" and row.line == 1 for row in matches[0].evidence)
        assert {(row.file, row.revision) for row in matches[0].evidence} >= {
            ("serving.py", "base"), ("serving.py", "head"),
        }


def test_notebook_failure_stays_revision_tagged_and_legacy_report_round_trips(repository, tmp_path):
    repo, base, _ = repository
    (repo / "invalid.ipynb").write_text("{broken", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add malformed notebook")
    reader = GitReader(repo)
    report = compare_repository(reader, base, "HEAD")
    assert report.coverage == "partial"
    assert [(row.path, row.revision) for row in report.parse_failures] == [
        ("invalid.ipynb", "head")
    ]
    path = tmp_path / "old-v1.sqlite"
    legacy = CompareReport.model_validate(report.model_dump(exclude={"parse_failures"}))
    assert '"parse_failures"' not in legacy.as_json()
    persist_comparison(legacy, reader, path)
    assert HistoryIndex(path, reader).load_report(str(legacy.report_id), 0) == legacy.as_json()
