import json
import time
from uuid import UUID

import pytest

from impactanalyser.agents import (
    Budgets,
    OfflineProvider,
    Synthesis,
    synthesize,
    validate_synthesis,
)
from impactanalyser.history.models import CompareReport, Diagnostic


def report(certainty="inferred", count=1):
    evidence = {"file": "src.py", "line": 1, "snippet": "PRIVATE", "rule_id": "sql.read"}
    return CompareReport.model_validate(
        {
            "requested_base": "base",
            "requested_head": "head",
            "branch": None,
            "base_tip_sha": "a" * 40,
            "merge_base_sha": "a" * 40,
            "head_sha": "b" * 40,
            "report_id": UUID(int=1),
            "repository_id": "test",
            "created_at": "2026-12-01T00:00:00Z",
            "coverage": "complete",
            "diagnostics": [],
            "findings": [
                {
                    "consumer_id": f"py://consumer:f{i}",
                    "target_id": "pg://app/t/column/id",
                    "rule_id": "PG_REMOVED_COLUMN_READ",
                    "certainty": certainty,
                    "confidence": 0.7,
                    "evidence": [{**evidence, "revision": side} for side in ("base", "head")],
                }
                for i in range(count)
            ],
        }
    )


def test_offline_specialists_grounded_and_bounded():
    source = report(count=4)
    result = synthesize(source, budgets=Budgets(max_findings=2))
    assert len(result.specialists) == 3 and result.omitted_findings == 2
    for specialist in result.specialists:
        assert not specialist.fallback
        assert len(specialist.claims) == 2
        assert specialist.claims[0].finding_id == "/findings/0"
    validate_synthesis(source, result)
    assert "PRIVATE" not in result.model_dump_json()


@pytest.mark.parametrize("mutation", ["certainty", "citation"])
def test_diagnostic_claims_are_bounded_risk_only_and_validated(mutation):
    source = report(count=0).model_copy(
        update={
            "coverage": "partial",
            "diagnostics": [Diagnostic(rule_id="oracle.dynamic_sql", reason="PRIVATE")] * 4,
        }
    )
    result = synthesize(source, budgets=Budgets(max_diagnostics=2))
    assert result.omitted_diagnostics == 2
    assert all(not role.claims for role in result.specialists[:2])
    claims = result.specialists[-1].claims
    assert [c.finding_id for c in claims] == ["/diagnostics/0", "/diagnostics/1"]
    assert all(c.evidence_ids == (c.finding_id,) and c.certainty == "unknown" for c in claims)
    assert "PRIVATE" not in result.model_dump_json()
    validate_synthesis(source, Synthesis.model_validate_json(result.model_dump_json()))
    payload = result.model_dump(mode="json")
    claim = payload["specialists"][-1]["claims"][0]
    if mutation == "certainty":
        claim["certainty"] = "confirmed"
    else:
        claim["evidence_ids"] = ["/diagnostics/1"]
    with pytest.raises(ValueError, match="grounding|certainty"):
        validate_synthesis(source, Synthesis.model_validate_json(json.dumps(payload)))


def test_provider_hooks_receive_only_bounded_projections_and_round_trip():
    recorded = []

    class Provider(OfflineProvider):
        def generate(self, request_json, *, timeout_seconds):
            recorded.append(request_json)
            return super().generate(request_json, timeout_seconds=timeout_seconds)

    source = report(count=16)
    result = synthesize(source, Provider(), budgets=Budgets(max_bytes=1024, max_evidence=1))
    assert all(0 < len(x.encode()) <= 1024 and "PRIVATE" not in x for x in recorded)
    assert len(recorded) == 3 and result.omitted_findings > 0
    assert not any(s.fallback for s in result.specialists)
    validate_synthesis(source, Synthesis.model_validate_json(result.model_dump_json()))
    payload = json.loads(result.model_dump_json())
    payload["specialists"][0]["claims"][0]["statement"] = "A fabricated outcome"
    with pytest.raises(ValueError, match="grounding"):
        validate_synthesis(source, Synthesis.model_validate_json(json.dumps(payload)))


@pytest.mark.parametrize(
    "fault", ["madeup", "unrelated", "upgrade", "free_text", "malformed", "error", "timeout"]
)
def test_provider_cannot_invent_or_strengthen_claims(fault):
    class Provider:
        def generate(self, request_json, *, timeout_seconds):
            assert "PRIVATE" not in request_json
            if fault == "error":
                raise RuntimeError("sensitive failure")
            if fault == "timeout":
                time.sleep(0.2)
            if fault == "malformed":
                return "["
            claim = {
                "finding_id": "/findings/0",
                "evidence_ids": ["/findings/0/evidence/0"],
                "certainty": "unknown",
            }
            if fault == "madeup":
                claim["finding_id"] = "/findings/999"
            if fault == "unrelated":
                claim["evidence_ids"] = ["/findings/1/evidence/0"]
            if fault == "upgrade":
                claim["certainty"] = "confirmed"
            if fault == "free_text":
                claim["text"] = "invented claim"
            return json.dumps({"claims": [claim]})

    result = synthesize(report("unknown", 2), Provider(), budgets=Budgets(timeout_seconds=0.05))
    assert all(s.fallback for s in result.specialists)
    assert all(c.certainty == "unknown" for s in result.specialists for c in s.claims)
