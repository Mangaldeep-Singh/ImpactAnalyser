"""FastAPI application for local revision comparisons and stored reports."""

from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from impactanalyser import __version__
from impactanalyser.api.service import (
    CallersRequest,
    CompareRequest,
    GroupedGates,
    InvalidComparison,
    ProfileRequest,
    RefsRequest,
    ReportDetail,
    ReportService,
    ReportSummary,
    SourceSearchRequest,
    StoreUnavailable,
    canonical_report_id,
)
from impactanalyser.export.evidence import EvidenceDiff
from impactanalyser.export.executive import ExecutiveFormat
from impactanalyser.governance import SignoffLedger, SignoffRequest
from impactanalyser.history.callers import CallerReport
from impactanalyser.history.models import BlastRadius, HistoryRecord, RepositoryRefs
from impactanalyser.history.search import SearchReport
from impactanalyser.languages.registry import RepositoryProfile


class Health(HistoryRecord):
    status: str = "ok"
    version: str = __version__
    api_version: str = "v1"
    report_schema_version: str = "1.0"


def _uuid(value: str) -> UUID:
    try:
        return canonical_report_id(value)
    except ValueError:
        raise HTTPException(422, "Invalid report ID") from None


def create_app(service: ReportService | None = None) -> FastAPI:
    reports = service if service is not None else ReportService.from_environment()
    app = FastAPI(title="ImpactAnalyser", version=__version__)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    @app.exception_handler(InvalidComparison)
    async def invalid_comparison(request: Request, exc: InvalidComparison) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(StoreUnavailable)
    async def unavailable_store(request: Request, exc: StoreUnavailable) -> JSONResponse:
        return JSONResponse({"detail": "Report store unavailable"}, status_code=503)

    @app.get("/v1/health", response_model=Health)
    def health() -> Health:
        return Health()

    @app.post("/v1/compare", response_model=ReportDetail, status_code=201)
    def compare(request: CompareRequest) -> ReportDetail:
        return reports.compare(request)

    @app.post("/api/v1/repos/profile", response_model=RepositoryProfile)
    def profile(request: ProfileRequest) -> RepositoryProfile:
        return reports.profile(request)

    @app.post("/api/v1/repos/refs", response_model=RepositoryRefs)
    def refs(request: RefsRequest) -> RepositoryRefs:
        return reports.refs(request)

    @app.post("/v1/callers", response_model=CallerReport)
    def callers(request: CallersRequest) -> CallerReport:
        return reports.callers(request)

    @app.post("/v1/source-search", response_model=SearchReport)
    def source_search(request: SourceSearchRequest) -> SearchReport:
        return reports.search(request)

    @app.get("/v1/reports", response_model=list[ReportSummary])
    def list_reports(limit: int = Query(default=50, ge=1, le=100)) -> list[ReportSummary]:
        return reports.list_reports(limit)

    @app.get("/reports/{report_id}")
    def original_report(report_id: str) -> Response:
        result = reports.lookup(_uuid(report_id))
        if result is None:
            raise HTTPException(404, "Report not found")
        return Response(result.payload, media_type="application/json")

    @app.get("/v1/reports/{report_id}", response_model=ReportDetail)
    def report_details(report_id: str) -> ReportDetail:
        detail = reports.get(_uuid(report_id))
        if detail is None:
            raise HTTPException(404, "Report not found")
        return detail

    @app.get("/v1/reports/{report_id}/blast-radius", response_model=BlastRadius | None)
    def blast_radius(report_id: str) -> BlastRadius | None:
        return report_details(report_id).report.graph

    @app.get("/v1/reports/{report_id}/gates", response_model=GroupedGates)
    def manual_gates(report_id: str) -> GroupedGates:
        return report_details(report_id).gates

    @app.get("/api/v1/reports/{report_id}/signoffs", response_model=SignoffLedger)
    def get_signoffs(report_id: str) -> SignoffLedger:
        ledger = reports.signoffs(_uuid(report_id))
        if ledger is None:
            raise HTTPException(404, "Report not found")
        return ledger

    @app.post("/api/v1/reports/{report_id}/signoffs", response_model=SignoffLedger, status_code=201)
    def record_signoff(report_id: str, request: SignoffRequest) -> SignoffLedger:
        ledger = reports.record_signoff(_uuid(report_id), request)
        if ledger is None:
            raise HTTPException(404, "Report not found")
        return ledger

    @app.get("/api/v1/reports/{report_id}/evidence-diff", response_model=EvidenceDiff)
    def report_evidence(
        report_id: str,
        path: str = Query(min_length=1, max_length=4096),
        line: int = Query(default=1, ge=1, le=10_000_000),
        radius: int = Query(default=5, ge=0, le=20),
    ) -> EvidenceDiff:
        result = reports.evidence(_uuid(report_id), path, line, radius)
        if result is None:
            raise HTTPException(404, "Report not found")
        return result

    @app.get("/api/v1/reports/{report_id}/export")
    def export_report(report_id: str, format: ExecutiveFormat) -> Response:
        identity = _uuid(report_id)
        content = reports.export(identity, format)
        if content is None:
            raise HTTPException(404, "Report not found")
        html = format == ExecutiveFormat.HTML
        suffix = "html" if html else "md"
        return Response(
            content, media_type="text/html" if html else "text/markdown",
            headers={
                "Content-Disposition": f'attachment; filename="impact-{identity}.{suffix}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    return app
