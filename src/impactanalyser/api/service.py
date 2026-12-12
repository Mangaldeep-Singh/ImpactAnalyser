"""Read-only local repository analysis and a repository-scoped report catalog."""

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from impactanalyser.agents import Synthesis, synthesize
from impactanalyser.export.evidence import EvidenceDiff, evidence_diff
from impactanalyser.export.executive import ExecutiveFormat, render_executive
from impactanalyser.governance import (
    GateReview,
    Signoff,
    SignoffLedger,
    SignoffRequest,
    in_scope_gate,
    scope_paths,
)
from impactanalyser.history.callers import CallerReport, read_callers
from impactanalyser.history.comparison import compare_repository, persist_comparison
from impactanalyser.history.git_reader import GitReader, HistoryError
from impactanalyser.history.index import ReportArchive, StoredComparison, repository_id
from impactanalyser.history.models import CompareReport, Diagnostic, HistoryRecord, RepositoryRefs
from impactanalyser.history.search import SearchMode, SearchReport, search_source
from impactanalyser.languages.registry import (
    RepositoryProfile,
    profile_revision,
    validate_languages,
)
from impactanalyser.migration.planning import (
    Gate,
    MigrationPlan,
    VerificationReport,
    plan_migration,
    verify_migration,
)


class InvalidComparison(ValueError):
    """A repository or revision cannot be used for a local comparison."""


class StoreUnavailable(ValueError):
    """The configured report store is missing or invalid."""


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)

    repo_path: str = Field(min_length=1, max_length=4096)
    base: str = Field(default="main", min_length=1, max_length=512)
    head: str | None = Field(default=None, min_length=1, max_length=512)
    working_tree: bool = False
    include_synthesis: bool = False
    include_plan: bool = False
    include_verification: bool = False
    languages: list[str] | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _head_mode(self) -> "CompareRequest":
        if self.working_tree and self.head is not None:
            raise ValueError("Omit head for a working-tree preview")
        return self

    @field_validator("languages")
    @classmethod
    def _supported_languages(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            validate_languages(value)
        return value


class ProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    repo_path: str = Field(min_length=1, max_length=4096)
    ref: str = Field(default="HEAD", min_length=1, max_length=512)


class RefsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    repo_path: str = Field(min_length=1, max_length=4096)


class CallersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    repo_path: str = Field(min_length=1, max_length=4096)
    symbol: str = Field(min_length=1, max_length=512)
    ref: str = Field(default="HEAD", min_length=1, max_length=512)


class SourceSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    repo_path: str = Field(min_length=1, max_length=4096)
    query: str = Field(min_length=1, max_length=512)
    ref: str = Field(default="HEAD", min_length=1, max_length=512)
    mode: SearchMode


class GateDetail(HistoryRecord):
    gate: Gate
    diagnostic: Diagnostic | None = None


class GroupedGates(HistoryRecord):
    in_scope: list[GateDetail]
    baseline: list[GateDetail]


class ReportSummary(HistoryRecord):
    report_id: UUID
    repository_id: str
    requested_base: str
    requested_head: str
    created_at: datetime


def canonical_report_id(value: str) -> UUID:
    identity = UUID(value)
    if value != str(identity):
        raise ValueError("Invalid report ID")
    return identity


class ReportEnrichment(HistoryRecord):
    gates: GroupedGates
    synthesis: Synthesis | None = None
    migration_plan: MigrationPlan | None = None
    verification: VerificationReport | None = None


class ReportDetail(ReportEnrichment):
    report: CompareReport
    _stored_payload: str | None = PrivateAttr(default=None)

    @model_serializer(mode="wrap", when_used="json")
    def report_json(self, serialize: SerializerFunctionWrapHandler):
        value = serialize(self)
        value["report"] = json.loads(self._stored_payload or self.report.as_json())
        return value


def group_gates(report: CompareReport, plan: MigrationPlan) -> GroupedGates:
    scoped_paths = scope_paths(report)
    in_scope: list[GateDetail] = []
    baseline: list[GateDetail] = []
    for gate in plan.manual_gates:
        pointer = gate.evidence_id or ""
        diagnostic = (
            report.diagnostics[int(pointer.rsplit("/", 1)[1])]
            if pointer.startswith("/diagnostics/") else None
        )
        destination = (
            in_scope if in_scope_gate(report, gate.evidence_id, scoped_paths) else baseline
        )
        destination.append(GateDetail(gate=gate, diagnostic=diagnostic))
    return GroupedGates(in_scope=in_scope, baseline=baseline)


def _ledger(report: CompareReport, current: bool, audit: list[Signoff]) -> SignoffLedger:
    latest = {entry.gate_id: entry.decision for entry in audit}
    gates = group_gates(report, plan_migration(report))
    return SignoffLedger(
        report_id=report.report_id, current=current, audit=audit,
        gates=[
            GateReview(
                gate_id=pointer,
                status=latest.get(pointer, "pending") if current else "stale",
            )
            for item in gates.in_scope if (pointer := item.gate.evidence_id) is not None
        ],
    )


class ReportService:
    def __init__(
        self, store_dir: Path, repository_root: Path, *, report_db: Path | None = None
    ) -> None:
        self.store_dir = store_dir.resolve()
        self.repository_root = repository_root.resolve()
        self.report_db = report_db.absolute() if report_db is not None else None

    @classmethod
    def from_environment(cls) -> "ReportService":
        return cls(
            Path(
                os.environ.get("IMPACTANALYSER_STORE_DIR", Path.home() / ".impactanalyser/reports")
            ),
            Path(os.environ.get("IMPACTANALYSER_REPOSITORY_ROOT", Path.cwd())),
            report_db=Path(value)
            if (value := os.environ.get("IMPACTANALYSER_REPORT_DB"))
            else None,
        )

    def _reader(self, value: str) -> GitReader:
        try:
            path = Path(value)
            if (
                ".." in path.parts
                or "\0" in value
                or value.startswith(("\\\\", "//"))
                or (path.drive and not path.is_absolute())
            ):
                raise InvalidComparison("Repository path is outside the allowed scope")
            root = (self.repository_root / path).resolve(strict=True)
            if not root.is_relative_to(self.repository_root) or not root.is_dir():
                raise InvalidComparison("Repository directory is outside the allowed scope")
            reader = GitReader(root)
            if reader.root.resolve() != root:
                raise InvalidComparison("Select the root of a Git checkout")
            if not all(
                path.resolve().is_relative_to(self.repository_root)
                for path in (reader.git_dir, reader.common_dir)
            ):
                raise InvalidComparison("Repository metadata is outside the allowed scope")
            return reader
        except (HistoryError, OSError, RuntimeError, UnicodeError) as exc:
            raise InvalidComparison("Repository directory is missing or unavailable") from exc

    def refs(self, request: RefsRequest) -> RepositoryRefs:
        reader = self._reader(request.repo_path)
        try:
            return reader.list_refs()
        except (HistoryError, OSError, UnicodeError) as exc:
            raise InvalidComparison("Repository refs are unavailable") from exc

    def profile(self, request: ProfileRequest, *, base: str | None = None) -> RepositoryProfile:
        reader = self._reader(request.repo_path)
        try:
            if base is not None:
                reader.resolve(base)
            return profile_revision(reader, request.ref)
        except (HistoryError, OSError, ValueError, RecursionError) as exc:
            raise InvalidComparison("Revisions are invalid or unavailable for profiling") from exc

    def callers(self, request: CallersRequest) -> CallerReport:
        reader = self._reader(request.repo_path)
        try:
            return read_callers(reader, request.symbol.strip(), request.ref)
        except HistoryError as exc:
            message = str(exc)
            if message.startswith(("Callable not found:", "Ambiguous ")):
                raise InvalidComparison(message) from exc
            raise InvalidComparison("Revision or caller lookup is unavailable") from exc
        except (OSError, ValueError, RecursionError) as exc:
            raise InvalidComparison("Revision or caller lookup is unavailable") from exc

    def search(self, request: SourceSearchRequest) -> SearchReport:
        reader = self._reader(request.repo_path)
        try:
            return search_source(reader, request.ref, request.mode, request.query)
        except (HistoryError, OSError, RecursionError) as exc:
            raise InvalidComparison("Revision or source search is unavailable") from exc
        except ValueError as exc:
            raise InvalidComparison(str(exc)) from exc

    def compare(self, request: CompareRequest) -> ReportDetail:
        reader = self._reader(request.repo_path)
        try:
            report = compare_repository(
                reader, request.base, request.head, languages=request.languages,
                working_tree=request.working_tree,
            )
        except (HistoryError, OSError, ValueError) as exc:
            raise InvalidComparison("Revisions are invalid or unavailable for comparison") from exc
        options = (
            request.include_synthesis,
            request.include_plan or request.include_verification,
            request.include_verification,
        )
        detail = self._detail(report, options)
        path = self.store_dir / f"{repository_id(reader)}.sqlite"
        try:
            if any(
                self.store_dir.is_relative_to(root.resolve())
                for root in (reader.root, reader.git_dir, reader.common_dir)
            ):
                raise StoreUnavailable("Report store is unavailable")
            self.store_dir.mkdir(parents=True, exist_ok=True)
            enrichment = ReportEnrichment.model_validate(detail.model_dump(exclude={"report"}))
            persist_comparison(report, reader, path, detail_payload=enrichment.model_dump_json())
        except (HistoryError, OSError, sqlite3.Error) as exc:
            raise StoreUnavailable("Report store is unavailable") from exc
        return detail

    def _archives(self) -> list[ReportArchive]:
        paths = sorted(self.store_dir.glob("*.sqlite"))
        if self.report_db is not None and self.report_db not in paths:
            paths.insert(0, self.report_db)
        return [ReportArchive(path) for path in paths]

    def _locate(self, report_id: UUID) -> tuple[ReportArchive, StoredComparison] | None:
        now = int(datetime.now(UTC).timestamp())
        try:
            archives = self._archives()
            if not archives:
                raise StoreUnavailable("Report store is unavailable")
            for archive in archives:
                if stored := archive.lookup(str(report_id), now):
                    return archive, stored
        except (HistoryError, OSError, sqlite3.Error) as exc:
            raise StoreUnavailable("Report store is unavailable") from exc
        return None

    def lookup(self, report_id: UUID) -> StoredComparison | None:
        located = self._locate(report_id)
        return located[1] if located else None

    def _report_reader(self, stored: StoredComparison) -> GitReader:
        if not stored.checkout:
            raise InvalidComparison("The report has no local checkout recorded")
        reader = self._reader(stored.checkout)
        if repository_id(reader) != stored.report.repository_id:
            raise InvalidComparison("The report checkout no longer matches its repository")
        return reader

    def _current(self, stored: StoredComparison) -> bool:
        report = stored.report
        if not stored.checkout or report.head_sha is None:
            return False
        try:
            reader = self._report_reader(stored)
            comparison = reader.compare(report.requested_base, report.requested_head)
            return (comparison.merge_base_sha, comparison.head_sha) == (
                report.merge_base_sha, report.head_sha,
            )
        except (InvalidComparison, HistoryError):
            return False

    def _audit(self, archive: ReportArchive, stored: StoredComparison) -> SignoffLedger:
        try:
            return _ledger(stored.report, self._current(stored), archive.signoffs(stored.report))
        except (HistoryError, OSError, sqlite3.Error, ValueError) as exc:
            raise StoreUnavailable("Report sign-off history is unavailable") from exc

    def signoffs(self, report_id: UUID) -> SignoffLedger | None:
        located = self._locate(report_id)
        return self._audit(*located) if located else None

    def _matching_archive(
        self, report: CompareReport,
    ) -> tuple[ReportArchive, StoredComparison] | None:
        if not self._archives():
            return None
        located = self._locate(report.report_id)
        if located is None:
            return None
        archive, stored = located
        if stored.report != report:
            raise InvalidComparison("The report differs from the archived comparison")
        return archive, stored

    def archived_signoffs(self, report: CompareReport) -> SignoffLedger | None:
        located = self._matching_archive(report)
        return self._audit(*located) if located else None

    def output_exclusions(self, report: CompareReport) -> tuple[Path, ...]:
        located = self._matching_archive(report)
        if located is None or not located[1].checkout:
            return ()
        stored = located[1]
        assert stored.checkout is not None
        checkout = Path(stored.checkout).resolve()
        try:
            reader = self._report_reader(stored)
        except InvalidComparison:
            return (checkout,)
        return checkout, reader.git_dir.resolve(), reader.common_dir.resolve()

    def record_signoff(self, report_id: UUID, request: SignoffRequest) -> SignoffLedger | None:
        located = self._locate(report_id)
        if located is None:
            return None
        archive, stored = located
        ledger = self._audit(archive, stored)
        if not ledger.current:
            raise InvalidComparison("Sign-off requires a current committed comparison")
        if not any(gate.gate_id == request.gate_id for gate in ledger.gates):
            raise InvalidComparison("Gate is not an in-scope sign-off item for this report")
        try:
            reader = self._report_reader(stored)
            if any(
                archive.path.resolve().is_relative_to(root.resolve())
                for root in (reader.root, reader.git_dir, reader.common_dir)
            ):
                raise StoreUnavailable("The sign-off store must be outside the scanned checkout")
            archive.record_signoff(stored.report, request, datetime.now(UTC))
        except (HistoryError, OSError, sqlite3.Error) as exc:
            raise StoreUnavailable("Report sign-off could not be stored") from exc
        return self._audit(archive, stored)

    def evidence(self, report_id: UUID, path: str, line: int, radius: int) -> EvidenceDiff | None:
        stored = self.lookup(report_id)
        if stored is None:
            return None
        try:
            return evidence_diff(self._report_reader(stored), stored.report, path, line, radius)
        except (HistoryError, OSError) as exc:
            message = str(exc) if isinstance(exc, HistoryError) else "Evidence is unavailable"
            raise InvalidComparison(message) from exc

    def export(self, report_id: UUID, format: ExecutiveFormat) -> str | None:
        detail = self.get(report_id)
        if detail is None:
            return None
        return render_executive(detail, format, self.signoffs(report_id))

    def get(self, report_id: UUID) -> ReportDetail | None:
        located = self._locate(report_id)
        if located is None:
            return None
        archive, stored = located
        try:
            if stored.detail_payload is None:
                detail = self._detail(stored.report, stored.options)
            else:
                enrichment = ReportEnrichment.model_validate_json(stored.detail_payload)
                detail = ReportDetail(report=stored.report, **enrichment.model_dump())
        except ValueError as exc:
            raise StoreUnavailable("Report store is unavailable") from exc
        if (
            stored.checkout
            and detail.verification is not None
            and detail.migration_plan is not None
        ):
            detail = detail.model_copy(update={
                "verification": verify_migration(
                    stored.report, detail.migration_plan, ledger=self._audit(archive, stored),
                ),
            })
        detail._stored_payload = stored.payload
        return detail

    def list_reports(self, limit: int = 50) -> list[ReportSummary]:
        now = int(datetime.now(UTC).timestamp())
        try:
            reports = {
                report.report_id: report
                for archive in self._archives()
                for report in archive.list_reports(now, limit)
            }
        except (HistoryError, OSError, sqlite3.Error) as exc:
            raise StoreUnavailable("Report store is unavailable") from exc
        return [
            ReportSummary.model_validate(report.model_dump(include=set(ReportSummary.model_fields)))
            for report in sorted(
                reports.values(), key=lambda r: (r.created_at, r.report_id), reverse=True
            )[:limit]
        ]

    @staticmethod
    def _detail(report: CompareReport, options: tuple[bool, bool, bool]) -> ReportDetail:
        synthesis = synthesize(report) if options[0] else None
        plan = plan_migration(report, synthesis)
        return ReportDetail(
            report=report,
            synthesis=synthesis,
            gates=group_gates(report, plan),
            migration_plan=plan if options[1] else None,
            verification=verify_migration(
                report, plan, ledger=_ledger(report, report.head_sha is not None, []),
            ) if options[2] else None,
        )
