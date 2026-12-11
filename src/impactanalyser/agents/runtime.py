"""Providers select grounded observations. The host renders all factual statements."""

from concurrent.futures import Future, TimeoutError
from enum import StrEnum
from threading import BoundedSemaphore, Thread
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from impactanalyser.core.models import Certainty
from impactanalyser.history.models import CompareReport


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Budgets(Contract):
    max_findings: int = Field(default=16, ge=1, le=64)
    max_diagnostics: int = Field(default=16, ge=1, le=64)
    max_evidence: int = Field(default=4, ge=1, le=16)
    max_bytes: int = Field(default=32768, ge=1024, le=131072)
    timeout_seconds: float = Field(default=2.0, gt=0, le=30, allow_inf_nan=False)


class Role(StrEnum):
    SCHEMA = "schema_database_impact"
    APPLICATION = "application_api_consumers"
    RISK = "risk_evidence_synthesis"


class Fact(Contract):
    finding_id: str
    target_id: str
    consumer_id: str
    rule_id: str
    certainty: Certainty
    evidence_ids: tuple[str, ...]


class Request(Contract):
    role: Role
    facts: tuple[Fact, ...]


class Selection(Contract):
    finding_id: str = Field(max_length=80)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=16)
    certainty: Certainty


class Response(Contract):
    claims: tuple[Selection, ...] = Field(max_length=64)


class Claim(Selection):
    statement: str


class Specialist(Contract):
    role: Role
    claims: tuple[Claim, ...] = Field(max_length=64)
    fallback: Literal["timeout", "provider_error", "invalid_response", "capacity"] | None = None


class Synthesis(Contract):
    schema_version: Literal["1.0"] = "1.0"
    report_id: UUID
    budgets: Budgets
    omitted_findings: int = Field(ge=0)
    omitted_diagnostics: int = Field(default=0, ge=0)
    diagnostics_count: int = Field(ge=0)
    coverage: Literal["complete", "partial"]
    specialists: tuple[Specialist, ...] = Field(min_length=3, max_length=3)


class Provider(Protocol):
    """Trusted provider hook. Integrations must also enforce transport deadlines."""

    def generate(self, request_json: str, *, timeout_seconds: float) -> str: ...


def _offline(request: Request) -> Response:
    return Response(
        claims=tuple(
            Selection(finding_id=f.finding_id, evidence_ids=f.evidence_ids, certainty=f.certainty)
            for f in request.facts
        )
    )


class OfflineProvider:
    def generate(self, request_json: str, *, timeout_seconds: float) -> str:
        return _offline(Request.model_validate_json(request_json)).model_dump_json()


_ORDER = (Certainty.CONFIRMED, Certainty.INFERRED, Certainty.UNKNOWN)
_SLOTS = BoundedSemaphore(3)


def _requests(report: CompareReport, budgets: Budgets) -> tuple[list[Request], int, int]:
    facts: list[Fact] = []
    size = 96  # Covers the role, JSON object, array delimiters and separators.
    for index, finding in enumerate(report.findings[: budgets.max_findings]):
        if any(
            len(field) > 512 for field in (finding.target_id, finding.consumer_id, finding.rule_id)
        ):
            continue
        pointer = f"/findings/{index}"
        evidence = finding.evidence[: budgets.max_evidence]
        weakest = max(
            [finding.certainty, *(e.certainty for e in evidence if e.certainty)], key=_ORDER.index
        )
        fact = Fact(
            finding_id=pointer,
            target_id=finding.target_id,
            consumer_id=finding.consumer_id,
            rule_id=finding.rule_id,
            certainty=weakest,
            evidence_ids=tuple(f"{pointer}/evidence/{i}" for i in range(len(evidence))),
        )
        cost = len(fact.model_dump_json().encode()) + 1
        if size + cost > budgets.max_bytes:
            break
        size += cost
        facts.append(fact)
    diagnostics: list[Fact] = []
    limit = min(budgets.max_diagnostics, 64 - len(facts))
    for index, diagnostic in enumerate(report.diagnostics[:limit]):
        if len(diagnostic.rule_id) > 512:
            continue
        pointer = f"/diagnostics/{index}"
        observation = Fact(
            finding_id=pointer,
            target_id="",
            consumer_id="",
            rule_id=diagnostic.rule_id,
            certainty=Certainty.UNKNOWN,
            evidence_ids=(pointer,),
        )
        cost = len(observation.model_dump_json().encode()) + 1
        if size + cost > budgets.max_bytes:
            break
        size += cost
        diagnostics.append(observation)
    requests = []
    for role in Role:
        subset = tuple(
            f
            for f in facts
            if role == Role.RISK
            or (
                role == Role.SCHEMA and f.target_id.startswith(("pg://", "oracle://", "mysql://",
                                                               "tsql://"))
            )
            or (
                role == Role.APPLICATION and f.consumer_id.startswith(
                    ("api://", "py://", "ml://", "ts://", "js://", "java://")
                )
            )
        )
        if role == Role.RISK:
            subset += tuple(diagnostics)
        requests.append(Request(role=role, facts=subset))
    return requests, len(report.findings) - len(facts), len(report.diagnostics) - len(diagnostics)


def _claims(request: Request, response: Response) -> tuple[Claim, ...]:
    facts = {f.finding_id: f for f in request.facts}
    result = []
    for selection in response.claims:
        fact = facts.pop(selection.finding_id, None)
        if (
            fact is None
            or not set(selection.evidence_ids) <= set(fact.evidence_ids)
            or _ORDER.index(selection.certainty) < _ORDER.index(fact.certainty)
        ):
            raise ValueError("Invalid grounding or certainty")
        if fact.finding_id.startswith("/diagnostics/"):
            statement = f"{fact.rule_id} requires review."
        elif fact.rule_id == "DML_WRITE_TO_READ":
            statement = f"A write to {fact.target_id} may affect {fact.consumer_id}."
        elif fact.rule_id == "CALLABLE_BODY_CHANGED":
            statement = f"Review {fact.consumer_id} after the body change to {fact.target_id}."
        elif fact.rule_id == "ml_training_serving_skew":
            statement = (
                f"Review training-serving skew between {fact.target_id} and {fact.consumer_id}."
            )
        elif request.role == Role.SCHEMA:
            statement = f"{fact.target_id} is the change target under {fact.rule_id}."
        elif request.role == Role.APPLICATION:
            statement = f"{fact.consumer_id} references the affected target {fact.target_id}."
        else:
            statement = f"{fact.rule_id} links {fact.target_id} to {fact.consumer_id}."
        result.append(Claim(**selection.model_dump(), statement=statement))
    if facts:
        raise ValueError("Provider omitted a selected observation")
    return tuple(result)


def _call(provider: Provider, request: str, seconds: float) -> Future[str]:
    future: Future[str] = Future()

    def run() -> None:
        try:
            future.set_result(provider.generate(request, timeout_seconds=seconds))
        except Exception as exc:
            future.set_exception(exc)
        finally:
            _SLOTS.release()

    try:
        Thread(target=run, daemon=True).start()
    except RuntimeError:
        _SLOTS.release()
        raise
    return future


def _specialist(request: Request, provider: Provider | None, budgets: Budgets) -> Specialist:
    reason: Literal["timeout", "capacity", "provider_error", "invalid_response"] | None = None
    if provider is not None and request.facts:
        if not _SLOTS.acquire(blocking=False):
            reason = "capacity"
        else:
            try:
                raw = _call(provider, request.model_dump_json(), budgets.timeout_seconds).result(
                    timeout=budgets.timeout_seconds
                )
            except TimeoutError:
                reason = "timeout"
            except Exception:
                reason = "provider_error"
            else:
                try:
                    if (
                        not isinstance(raw, str)
                        or len(raw) > budgets.max_bytes
                        or len(raw.encode()) > budgets.max_bytes
                    ):
                        raise ValueError("Invalid response size")
                    claims = _claims(request, Response.model_validate_json(raw))
                    return Specialist(role=request.role, claims=claims)
                except ValueError:
                    reason = "invalid_response"
    return Specialist(
        role=request.role, claims=_claims(request, _offline(request)), fallback=reason
    )


def synthesize(
    report: CompareReport, provider: Provider | None = None, *, budgets: Budgets | None = None
) -> Synthesis:
    limits = budgets or Budgets()
    requests, omitted, omitted_diagnostics = _requests(report, limits)
    return Synthesis(
        report_id=report.report_id,
        budgets=limits,
        omitted_findings=omitted,
        omitted_diagnostics=omitted_diagnostics,
        diagnostics_count=len(report.diagnostics),
        coverage=report.coverage,
        specialists=tuple(_specialist(r, provider, limits) for r in requests),
    )


def validate_synthesis(report: CompareReport, synthesis: Synthesis) -> None:
    """Recheck persisted claims against this report before a downstream consumer uses them."""
    requests, omitted, omitted_diagnostics = _requests(report, synthesis.budgets)
    if (
        report.report_id != synthesis.report_id
        or omitted != synthesis.omitted_findings
        or omitted_diagnostics != synthesis.omitted_diagnostics
        or synthesis.coverage != report.coverage
        or synthesis.diagnostics_count != len(report.diagnostics)
    ):
        raise ValueError("Synthesis report mismatch")
    for request, specialist in zip(requests, synthesis.specialists, strict=True):
        selections = tuple(
            Selection(**c.model_dump(exclude={"statement"})) for c in specialist.claims
        )
        if (
            request.role != specialist.role
            or _claims(request, Response(claims=selections)) != specialist.claims
        ):
            raise ValueError("Invalid synthesis grounding")
