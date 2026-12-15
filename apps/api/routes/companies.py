"""The company side of the web app: profile, documents, projects, dashboard.

GET   /companies                              your company (login required for every route)
GET   /companies/{id}                         profile, preferences, completeness
PATCH /companies/{id}                         edit details and matching preferences
GET   /companies/{id}/documents               documents with expiry status, plus missing ones
POST  /companies/{id}/documents               upload (or replace) a document
GET   /companies/{id}/documents/{doc}/file    the file itself
GET   /companies/{id}/projects                past projects
POST  /companies/{id}/projects                add a past project
GET   /companies/{id}/dashboard               the four summary cards
GET   /companies/{id}/activity                what the agents did, newest first
GET   /companies/{id}/analyses                bid analyses, newest first

The API reads the database directly. Only *agents* are restricted to the MCP
servers (so every tool call they make is audited); the API is ordinary
application code serving the person's own screens.
"""

import mimetypes
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import PurePath
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api import india
from apps.api.auth import CurrentUser, OwnCompany, refuse_in_demo, visible_tenders
from apps.api.presenters import DocStatus, document_status, headline
from core.config import get_settings
from core.storage import ObjectStore, get_object_store
from db.models import (
    Analysis,
    AuditLog,
    Company,
    CompanyDocument,
    DocumentFlag,
    Match,
    MatchRun,
    PastProject,
    Tender,
)
from db.models.enums import (
    AnalysisStatus,
    ClientType,
    CompanyDocType,
    FlagStatus,
    HumanDecision,
    MsmeCategory,
    Recommendation,
    TenderStatus,
)
from db.session import get_sessions
from notifications.digest import smtp_config

router = APIRouter(prefix="/companies", tags=["companies"])
IST = ZoneInfo("Asia/Kolkata")

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)]
Store = Annotated[ObjectStore, Depends(get_object_store)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]

DOC_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
DOC_MAGIC = (b"%PDF-", b"\x89PNG", b"\xff\xd8\xff")
# Documents a complete profile holds (tenders ask for these almost every time).
CORE_DOCS = (
    CompanyDocType.GST,
    CompanyDocType.PAN,
    CompanyDocType.UDYAM,
    CompanyDocType.AUDITED_FINANCIALS,
)


# --- views -----------------------------------------------------------------------------


class CompanySummary(BaseModel):
    id: uuid.UUID
    name: str
    state: str | None
    sectors: list[str]


class TurnoverYear(BaseModel):
    financial_year: str
    turnover: Decimal


class Completeness(BaseModel):
    percent: int
    missing: list[str] = Field(description="What would complete the profile, in words.")
    missing_documents: int = Field(description="Documents flagged missing by an analysis.")


class DigestSettings(BaseModel):
    channels: list[Literal["telegram", "email"]] = Field(
        description="Where this company's digest goes: channels the site can send on and "
        "the company has an address for."
    )
    available: list[Literal["telegram", "email"]] = Field(
        description="Channels this site can send on at all (a Telegram bot token, an SMTP "
        "server). Empty: there is no digest here, so the app doesn't offer one.",
    )
    time: str = Field(description="When the daily digest goes out (one schedule for everyone).")


class MatchingDefaults(BaseModel):
    """Global matching settings, shown read-only."""

    min_score: int
    min_days_to_deadline: int
    max_value_multiple: int


class CompanyView(BaseModel):
    id: uuid.UUID
    name: str
    contact_name: str | None
    founded_year: int | None
    gstin: str | None
    pan: str | None
    udyam_no: str | None
    msme_category: MsmeCategory | None
    state: str | None
    annual_turnover: list[TurnoverYear] = Field(description="Newest year first.")
    average_turnover_last_3_fy: Decimal | None
    net_worth: Decimal | None
    sectors: list[str]
    operating_states: list[str]
    keywords: list[str]
    min_tender_value: Decimal | None
    max_tender_value: Decimal | None
    effective_max_tender_value: Decimal | None = Field(
        description="The ceiling matching uses: max_tender_value, or a multiple of turnover."
    )
    notify_email: str | None
    telegram_chat_id: str | None
    digest: DigestSettings
    matching: MatchingDefaults
    completeness: Completeness


class TurnoverYearIn(BaseModel):
    financial_year: str = Field(description='e.g. "2024-25" (April 2024 to March 2025).')
    turnover: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]

    @field_validator("financial_year")
    @classmethod
    def _fy(cls, v: str) -> str:
        if not india.valid_financial_year(v.strip()):
            raise ValueError('a financial year like "2024-25"')
        return v.strip()


IdentityText = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)]


class CompanyUpdate(BaseModel):
    """Only the fields sent are changed; an empty string clears a text field.

    Business details (identity numbers, category, turnover, net worth) are
    what the person declares. The checkers still look for the documents that
    prove them (a CA certificate for turnover, a valid Udyam certificate for
    an MSE waiver), and each change is written to audit_log.
    """

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    contact_name: Name | None = None
    founded_year: Annotated[int, Field(ge=1850, le=2100)] | None = None
    gstin: IdentityText | None = None
    pan: IdentityText | None = None
    udyam_no: IdentityText | None = None
    msme_category: MsmeCategory | None = None
    state: str | None = None
    net_worth: Annotated[Decimal, Field(max_digits=18, decimal_places=2)] | None = None
    annual_turnover: Annotated[list[TurnoverYearIn], Field(max_length=10)] | None = Field(
        default=None, description="Replaces every year on record."
    )
    sectors: Annotated[list[Tag], Field(max_length=30)] | None = None
    operating_states: Annotated[list[Tag], Field(max_length=40)] | None = None
    keywords: Annotated[list[Tag], Field(max_length=50)] | None = None
    min_tender_value: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)] | None = None
    max_tender_value: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)] | None = None
    notify_email: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None
    ) = None
    telegram_chat_id: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=64, pattern=r"^-?\d*$")]
        | None
    ) = None

    @field_validator("sectors", "operating_states", "keywords")
    @classmethod
    def _dedupe(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        seen: dict[str, str] = {}
        for item in v:
            seen.setdefault(item.casefold(), item)
        return list(seen.values())

    @field_validator("gstin")
    @classmethod
    def _gstin(cls, v: str | None) -> str | None:
        if v and not india.GSTIN_RE.match(v):
            raise ValueError("a 15-character GSTIN, e.g. 07ABCDE1234F1Z5")
        return v

    @field_validator("pan")
    @classmethod
    def _pan(cls, v: str | None) -> str | None:
        if v and not india.PAN_RE.match(v):
            raise ValueError("a 10-character PAN, e.g. ABCDE1234F")
        return v

    @field_validator("udyam_no")
    @classmethod
    def _udyam(cls, v: str | None) -> str | None:
        if v and not india.UDYAM_RE.match(v):
            raise ValueError("a Udyam number like UDYAM-DL-07-0012345")
        return v

    @field_validator("state")
    @classmethod
    def _state(cls, v: str | None) -> str | None:
        if v and v not in india.STATES:
            raise ValueError("an Indian state or union territory")
        return v

    @field_validator("annual_turnover")
    @classmethod
    def _years(cls, v: list[TurnoverYearIn] | None) -> list[TurnoverYearIn] | None:
        if v is not None and len({y.financial_year for y in v}) != len(v):
            raise ValueError("each financial year once")
        return v

    @field_validator("notify_email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        if v and ("@" not in v or v.startswith("@") or v.endswith("@") or " " in v):
            raise ValueError("not an email address")
        return v

    @model_validator(mode="after")
    def _range(self) -> "CompanyUpdate":
        lo, hi = self.min_tender_value, self.max_tender_value
        if lo is not None and hi is not None and lo > hi:
            raise ValueError("min_tender_value is above max_tender_value")
        return self


class DocumentView(BaseModel):
    id: uuid.UUID
    doc_type: CompanyDocType
    title: str
    issued_by: str | None
    issued_on: date | None
    valid_until: date | None
    status: DocStatus
    days_left: int | None
    updated_at: datetime


class MissingDocumentView(BaseModel):
    flag_id: uuid.UUID
    doc_type: CompanyDocType
    reason: str
    tender_id: uuid.UUID | None
    analysis_id: uuid.UUID | None
    flagged_at: datetime


class DocumentsView(BaseModel):
    documents: list[DocumentView]
    missing: list[MissingDocumentView] = Field(
        description="Open flags: documents an analysis needed and the company doesn't have."
    )


class ProjectView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    client_name: str
    client_type: ClientType
    value: Decimal
    start_date: date | None
    end_date: date | None
    description: str | None
    certificate_on_file: bool


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    client_name: Name
    client_type: ClientType
    value: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
    start_date: date | None = None
    end_date: date | None = None
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None
    ) = None

    @model_validator(mode="after")
    def _dates(self) -> "ProjectIn":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date is after end_date")
        return self


class Card(BaseModel):
    value: int
    detail: str | None


class Dashboard(BaseModel):
    new_matches: Card
    closing_soon: Card
    bids_in_progress: Card
    documents_expiring: Card
    last_run_at: datetime | None


class ActivityItem(BaseModel):
    at: datetime
    kind: Literal["fetch", "matching", "analysis", "digest", "profile"]
    text: str
    detail: str | None = None
    analysis_id: uuid.UUID | None = None
    highlight: bool = Field(default=False, description="Needs the person (e.g. a decision).")


class AnalysisSummary(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    tender_title: str
    organization: str | None
    value_estimate: Decimal | None
    bid_deadline: datetime | None
    status: AnalysisStatus
    recommendation: Recommendation | None
    score: float | None
    headline: str | None
    decision: HumanDecision | None
    created_at: datetime
    updated_at: datetime


# --- helpers ---------------------------------------------------------------------------


async def _company(s: AsyncSession, company_id: uuid.UUID) -> Company:
    company = await s.get(Company, company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No company {company_id}.")
    return company


def _turnover(company: Company) -> tuple[list[TurnoverYear], Decimal | None]:
    years = sorted(
        (
            TurnoverYear(financial_year=fy, turnover=Decimal(str(v)))
            for fy, v in (company.annual_turnover or {}).items()
        ),
        key=lambda y: y.financial_year,
        reverse=True,
    )
    latest = years[:3]
    avg = sum((y.turnover for y in latest), Decimal(0)) / len(latest) if latest else None
    return years, avg.quantize(Decimal("0.01")) if avg is not None else None


def _today() -> date:
    return datetime.now(UTC).date()


async def _completeness(s: AsyncSession, company: Company, years: int) -> Completeness:
    docs = list(
        await s.scalars(select(CompanyDocument).where(CompanyDocument.company_id == company.id))
    )
    held = {d.doc_type for d in docs if document_status(d.valid_until, _today())[0] != "expired"}
    projects = await s.scalar(
        select(func.count()).select_from(PastProject).where(PastProject.company_id == company.id)
    )
    flags = await s.scalar(
        select(func.count(func.distinct(DocumentFlag.doc_type))).where(
            DocumentFlag.company_id == company.id, DocumentFlag.status == FlagStatus.OPEN
        )
    )
    checks: list[tuple[bool, str]] = [
        (bool(company.gstin), "GSTIN"),
        (bool(company.pan), "PAN"),
        (bool(company.udyam_no), "Udyam number"),
        (company.msme_category is not None, "MSME category"),
        (bool(company.state), "state"),
        (company.founded_year is not None, "year founded"),
        (years >= 3, "3 years of turnover"),
        (company.net_worth is not None, "net worth"),
        (bool(company.sectors), "service categories"),
        (bool(company.operating_states), "states"),
        (bool(company.notify_email or company.telegram_chat_id), "a digest channel"),
        ((projects or 0) > 0, "a past project"),
    ]
    checks += [(t in held, f"{t.replace('_', ' ')} document") for t in CORE_DOCS]
    checks.append((not flags, "flagged documents"))
    done = sum(ok for ok, _ in checks)
    return Completeness(
        percent=round(100 * done / len(checks)),
        missing=[what for ok, what in checks if not ok],
        missing_documents=flags or 0,
    )


async def _view(s: AsyncSession, company: Company) -> CompanyView:
    settings = get_settings()
    years, avg = _turnover(company)
    # Only channels that can really deliver: a site run without a Telegram bot
    # or a mail server mustn't promise a digest that never arrives.
    available: list[Literal["telegram", "email"]] = []
    if settings.telegram_bot_token:
        available.append("telegram")
    if smtp_config(settings) is not None:
        available.append("email")
    channels: list[Literal["telegram", "email"]] = []
    if "telegram" in available and company.telegram_chat_id:
        channels.append("telegram")
    if "email" in available and company.notify_email:
        channels.append("email")
    return CompanyView(
        id=company.id,
        name=company.name,
        contact_name=company.contact_name,
        founded_year=company.founded_year,
        gstin=company.gstin,
        pan=company.pan,
        udyam_no=company.udyam_no,
        msme_category=company.msme_category,
        state=company.state,
        annual_turnover=years,
        average_turnover_last_3_fy=avg,
        net_worth=company.net_worth,
        sectors=list(company.sectors or []),
        operating_states=list(company.operating_states or []),
        keywords=list(company.keywords or []),
        min_tender_value=company.min_tender_value,
        max_tender_value=company.max_tender_value,
        effective_max_tender_value=company.max_tender_value
        or (avg * settings.match_max_value_multiple if avg else None),
        notify_email=company.notify_email,
        telegram_chat_id=company.telegram_chat_id,
        digest=DigestSettings(channels=channels, available=available, time="13:15 IST"),
        matching=MatchingDefaults(
            min_score=settings.digest_min_score,
            min_days_to_deadline=settings.match_min_days_to_deadline,
            max_value_multiple=settings.match_max_value_multiple,
        ),
        completeness=await _completeness(s, company, len(years)),
    )


# --- profile ---------------------------------------------------------------------------


@router.get("")
async def list_companies(sessions: Sessions, user: CurrentUser) -> list[CompanySummary]:
    """Your company, as a list (one today; room for consultants with several)."""
    async with sessions() as s:
        rows = await s.scalars(select(Company).where(Company.id == user.company_id))
        return [
            CompanySummary(id=c.id, name=c.name, state=c.state, sectors=list(c.sectors or []))
            for c in rows
        ]


@router.get("/{company_id}")
async def get_company(company_id: OwnCompany, sessions: Sessions) -> CompanyView:
    async with sessions() as s:
        return await _view(s, await _company(s, company_id))


@router.patch("/{company_id}")
async def update_company(
    company_id: OwnCompany, body: CompanyUpdate, sessions: Sessions, user: CurrentUser
) -> CompanyView:
    refuse_in_demo(user)
    async with sessions() as s:
        company = await _company(s, company_id)
        changes = body.model_dump(exclude_unset=True)
        # Check the range against what is stored when only one end is sent.
        lo = changes.get("min_tender_value", company.min_tender_value)
        hi = changes.get("max_tender_value", company.max_tender_value)
        if lo is not None and hi is not None and lo > hi:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "min_tender_value is above max_tender_value"
            )
        # The PAN is part of the GSTIN; the two must agree (stored or sent).
        gstin = changes.get("gstin", company.gstin) or None
        pan = changes.get("pan", company.pan) or None
        if gstin and pan and india.pan_in_gstin(gstin) != pan:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The PAN doesn't match the GSTIN (its characters 3 to 12).",
            )
        if "annual_turnover" in changes:
            changes["annual_turnover"] = {
                y["financial_year"]: str(y["turnover"]) for y in changes["annual_turnover"] or []
            }
        diff: dict[str, dict[str, Any]] = {}
        for field, value in changes.items():
            value = value if value != "" else None  # empty strings clear text fields
            before = getattr(company, field)
            if before != value:
                diff[field] = _audit_change(field, before, value)
            setattr(company, field, value)
        if diff:
            # Bid decisions rest on these facts: keep who changed what, and when.
            s.add(
                AuditLog(
                    node="human_profile",
                    tool="profile.update",
                    input={
                        "company_id": str(company_id),
                        "user_id": str(user.user_id),
                        "changes": diff,
                    },
                    output_summary=", ".join(sorted(diff)),
                )
            )
        try:
            await s.commit()
        except IntegrityError as exc:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This GSTIN is already registered to another company."
            ) from exc
        await s.refresh(company)
        return await _view(s, company)


_MASKED = {"gstin", "pan", "udyam_no"}


def _audit_change(field: str, before: Any, after: Any) -> dict[str, Any]:
    """{from, to} for the audit log; identity numbers masked, money as text."""

    def show(v: Any) -> Any:
        if field in _MASKED:
            return india.mask(v)
        if isinstance(v, Decimal | MsmeCategory):
            return str(v)
        return v

    return {"from": show(before), "to": show(after)}


# --- documents -------------------------------------------------------------------------


def _doc_view(d: CompanyDocument) -> DocumentView:
    st, days = document_status(d.valid_until, _today())
    return DocumentView(
        id=d.id,
        doc_type=d.doc_type,
        title=d.title,
        issued_by=d.issued_by,
        issued_on=d.issued_on,
        valid_until=d.valid_until,
        status=st,
        days_left=days,
        updated_at=d.updated_at,
    )


@router.get("/{company_id}/documents")
async def list_documents(company_id: OwnCompany, sessions: Sessions) -> DocumentsView:
    async with sessions() as s:
        await _company(s, company_id)
        docs = await s.scalars(
            select(CompanyDocument)
            .where(CompanyDocument.company_id == company_id)
            .order_by(CompanyDocument.valid_until.asc().nulls_last(), CompanyDocument.title)
        )
        flags = await s.scalars(
            select(DocumentFlag)
            .where(DocumentFlag.company_id == company_id, DocumentFlag.status == FlagStatus.OPEN)
            .order_by(DocumentFlag.created_at.desc())
        )
        seen: set[str] = set()
        missing = []
        for f in flags:  # one row per document type, newest flag first
            if f.doc_type in seen:
                continue
            seen.add(f.doc_type)
            missing.append(
                MissingDocumentView(
                    flag_id=f.id,
                    doc_type=f.doc_type,
                    reason=f.reason,
                    tender_id=f.tender_id,
                    analysis_id=f.analysis_id,
                    flagged_at=f.created_at,
                )
            )
        return DocumentsView(documents=[_doc_view(d) for d in docs], missing=missing)


def company_document_key(company_id: uuid.UUID, document_id: uuid.UUID, suffix: str) -> str:
    return f"companies/{company_id}/documents/{document_id}{suffix}"


async def _read_upload(file: UploadFile) -> tuple[bytes, str]:
    suffix = PurePath((file.filename or "").replace("\\", "/")).suffix.lower()
    if suffix not in DOC_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "upload a PDF, PNG or JPEG")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"file exceeds {get_settings().max_upload_mb} MB",
        )
    if not data.startswith(DOC_MAGIC):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "upload a PDF, PNG or JPEG")
    return data, suffix


@router.post("/{company_id}/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    company_id: OwnCompany,
    sessions: Sessions,
    store: Store,
    user: CurrentUser,
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[CompanyDocType, Form()],
    title: Annotated[Name, Form()],
    issued_by: Annotated[str | None, Form(max_length=255)] = None,
    issued_on: Annotated[date | None, Form()] = None,
    valid_until: Annotated[date | None, Form()] = None,
    replaces: Annotated[uuid.UUID | None, Form(description="Document to replace")] = None,
) -> DocumentView:
    """Upload a document, or replace one (a renewed certificate). A document
    that is valid today resolves the open "missing" flags for its type."""
    refuse_in_demo(user)
    if issued_on and valid_until and issued_on > valid_until:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "issued_on is after valid_until")
    data, suffix = await _read_upload(file)
    async with sessions() as s:
        await _company(s, company_id)
        if replaces:
            doc = await s.get(CompanyDocument, replaces)
            if doc is None or doc.company_id != company_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, f"No document {replaces}.")
        else:
            doc = CompanyDocument(id=uuid.uuid4(), company_id=company_id)
            s.add(doc)
        key = company_document_key(company_id, doc.id, suffix)
        # Object first, then the row: a crash in between leaves an orphan file, never
        # a row pointing at nothing.
        await store.put(key, data, DOC_TYPES[suffix])
        doc.doc_type = doc_type
        doc.title = title
        doc.issued_by = (issued_by or "").strip() or None
        doc.issued_on = issued_on
        doc.valid_until = valid_until
        doc.file_key = key
        if document_status(valid_until, _today())[0] != "expired":
            await s.execute(
                update(DocumentFlag)
                .where(
                    DocumentFlag.company_id == company_id,
                    DocumentFlag.doc_type == doc_type,
                    DocumentFlag.status == FlagStatus.OPEN,
                )
                .values(status=FlagStatus.RESOLVED, resolved_at=func.now())
            )
        await s.commit()
        await s.refresh(doc)
        return _doc_view(doc)


@router.get("/{company_id}/documents/{document_id}/file")
async def document_file(
    company_id: OwnCompany, document_id: uuid.UUID, sessions: Sessions, store: Store
) -> Response:
    async with sessions() as s:
        doc = await s.get(CompanyDocument, document_id)
    if doc is None or doc.company_id != company_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No document {document_id}.")
    if not await store.exists(doc.file_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The file for this document is not stored.")
    media = mimetypes.guess_type(doc.file_key)[0] or "application/octet-stream"
    return Response(
        await store.get(doc.file_key),
        media_type=media,
        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"},
    )


# --- projects --------------------------------------------------------------------------


def _project_view(p: PastProject) -> ProjectView:
    return ProjectView(
        id=p.id,
        title=p.title,
        client_name=p.client_name,
        client_type=p.client_type,
        value=p.value,
        start_date=p.start_date,
        end_date=p.end_date,
        description=p.description,
        certificate_on_file=bool(p.completion_cert_key),
    )


@router.get("/{company_id}/projects")
async def list_projects(company_id: OwnCompany, sessions: Sessions) -> list[ProjectView]:
    async with sessions() as s:
        await _company(s, company_id)
        rows = await s.scalars(
            select(PastProject)
            .where(PastProject.company_id == company_id)
            .order_by(PastProject.end_date.desc().nulls_last(), PastProject.title)
        )
        return [_project_view(p) for p in rows]


@router.post("/{company_id}/projects", status_code=status.HTTP_201_CREATED)
async def add_project(
    company_id: OwnCompany, body: ProjectIn, sessions: Sessions, user: CurrentUser
) -> ProjectView:
    refuse_in_demo(user)
    async with sessions() as s:
        await _company(s, company_id)
        project = PastProject(company_id=company_id, **body.model_dump())
        s.add(project)
        await s.commit()
        await s.refresh(project)
        return _project_view(project)


# --- dashboard, activity, analyses -----------------------------------------------------


def _short_date(d: datetime | date) -> str:
    return f"{d.day} {d.strftime('%b')}"


def _inr_short(v: Decimal) -> str:
    if v >= 10_000_000:
        return f"₹{v / 10_000_000:.1f} Cr"
    if v >= 100_000:
        return f"₹{v / 100_000:.0f} L"
    return f"₹{v:,.0f}"


@router.get("/{company_id}/dashboard")
async def dashboard(company_id: OwnCompany, sessions: Sessions) -> Dashboard:
    now = datetime.now(UTC)
    min_score = get_settings().digest_min_score
    async with sessions() as s:
        await _company(s, company_id)
        run = await s.scalar(
            select(MatchRun)
            .where(MatchRun.company_id == company_id, MatchRun.status.in_(("completed", "partial")))
            .order_by(MatchRun.created_at.desc(), MatchRun.finished_at.desc().nulls_last())
            .limit(1)
        )
        # "Today" in India, where the users are: matches first made since midnight IST,
        # whichever run made them (a later run that day only adds the new ones).
        midnight = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
        new = (
            await s.scalar(
                select(func.count())
                .select_from(Match)
                .where(
                    Match.company_id == company_id,
                    Match.llm_score >= min_score,
                    Match.created_at >= midnight,
                )
            )
            or 0
        )

        closing = (
            await s.execute(
                select(func.count(), func.min(Tender.bid_deadline))
                .select_from(Match)
                .join(Tender, Tender.id == Match.tender_id)
                .where(
                    Match.company_id == company_id,
                    Match.llm_score >= min_score,
                    Tender.status == TenderStatus.OPEN,
                    Tender.bid_deadline > now,
                    Tender.bid_deadline <= now + timedelta(days=7),
                )
            )
        ).one()

        # One per tender: re-running an analysis doesn't make a second bid.
        bidding = (
            select(Analysis.tender_id)
            .join(Tender, Tender.id == Analysis.tender_id)
            .where(
                Analysis.company_id == company_id,
                Analysis.status != AnalysisStatus.FAILED,
                Analysis.decision.is_distinct_from(HumanDecision.NO_BID),
                (Tender.bid_deadline.is_(None)) | (Tender.bid_deadline > now),
            )
            .distinct()
        )
        in_progress = (
            await s.execute(
                select(func.count(), func.sum(Tender.value_estimate)).where(Tender.id.in_(bidding))
            )
        ).one()

        docs = list(
            await s.scalars(
                select(CompanyDocument)
                .where(CompanyDocument.company_id == company_id)
                .order_by(CompanyDocument.valid_until.asc().nulls_last())
            )
        )
    expiring = [
        d for d in docs if document_status(d.valid_until, now.date())[0] in ("expiring", "expired")
    ]
    first = expiring[0] if expiring else None
    doc_detail = None
    if first and first.valid_until:
        verb = "expired" if first.valid_until < now.date() else "expires"
        doc_detail = f"{first.title} · {verb} {_short_date(first.valid_until)}"
    count, total = in_progress
    return Dashboard(
        new_matches=Card(
            value=new,
            detail=f"from {run.open_tenders:,} tenders scanned" if run else "no matching run yet",
        ),
        closing_soon=Card(
            value=closing[0],
            detail=f"earliest: {_short_date(closing[1])}" if closing[1] else None,
        ),
        bids_in_progress=Card(
            value=count, detail=f"{_inr_short(total)} total value" if total else None
        ),
        documents_expiring=Card(value=len(expiring), detail=doc_detail),
        last_run_at=run.finished_at or run.created_at if run else None,
    )


@router.get("/{company_id}/activity")
async def activity(
    company_id: OwnCompany,
    sessions: Sessions,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ActivityItem]:
    """A readable feed assembled from what the system stores: matching runs,
    new tenders, analyses and digest sends. Nothing here is generated text."""
    since = datetime.now(UTC) - timedelta(days=7)
    items: list[ActivityItem] = []
    async with sessions() as s:
        await _company(s, company_id)
        runs = await s.scalars(
            select(MatchRun)
            .where(MatchRun.company_id == company_id, MatchRun.created_at >= since)
            .order_by(MatchRun.created_at.desc())
            .limit(5)
        )
        for r in runs:
            if r.status == "failed":
                items.append(
                    ActivityItem(
                        at=r.created_at, kind="matching", text="Matching run failed", detail=r.error
                    )
                )
                continue
            items.append(
                ActivityItem(
                    at=r.created_at,
                    kind="matching",
                    text=f"Checked {r.open_tenders:,} open tenders",
                )
            )
            items.append(
                ActivityItem(
                    at=r.created_at + timedelta(milliseconds=1),
                    kind="matching",
                    text=f"Filtered to {r.after_filters:,} by state, value and deadline",
                    detail="no LLM used",
                )
            )
            if r.finished_at:
                items.append(
                    ActivityItem(
                        at=r.finished_at,
                        kind="matching",
                        text=f"Ranked top {r.reranked} against your profile, kept {r.matched}",
                        detail=f"{r.tokens_in + r.tokens_out:,} tokens"
                        if r.llm_calls
                        else "no LLM call needed",
                    )
                )

        fetched = await s.execute(
            select(Tender.source, func.count(), func.max(Tender.created_at))
            .where(Tender.created_at >= since, visible_tenders(company_id))
            .group_by(Tender.source)
        )
        rows = fetched.all()
        if rows:
            total = sum(n for _, n, _ in rows)
            sources = ", ".join(
                sorted(
                    str(src).upper() if src != "manual" else "manual upload" for src, _, _ in rows
                )
            )
            items.append(
                ActivityItem(
                    at=max(at for _, _, at in rows),
                    kind="fetch",
                    text=f"Found {total:,} new tenders from {sources}",
                    detail="last 7 days",
                )
            )

        analyses = await s.execute(
            select(Analysis, Tender.title)
            .join(Tender, Tender.id == Analysis.tender_id)
            .where(Analysis.company_id == company_id, Analysis.updated_at >= since)
            .order_by(Analysis.updated_at.desc())
            .limit(10)
        )
        shown: set[uuid.UUID] = set()
        for a, title in analyses.all():
            if a.tender_id in shown:  # only the latest analysis of each tender
                continue
            shown.add(a.tender_id)
            if a.decision is not None and a.decided_at:
                verb = "bid on" if a.decision is HumanDecision.BID else "not bid on"
                items.append(
                    ActivityItem(
                        at=a.decided_at,
                        kind="analysis",
                        analysis_id=a.id,
                        text=f"Decided to {verb}: {title}",
                        detail=f"by {a.decided_by}" if a.decided_by else None,
                    )
                )
            elif a.status is AnalysisStatus.AWAITING_DECISION:
                items.append(
                    ActivityItem(
                        at=a.updated_at,
                        kind="analysis",
                        analysis_id=a.id,
                        text=f"Analysis ready: {title}",
                        detail="waiting for your decision",
                        highlight=True,
                    )
                )
            elif a.status is AnalysisStatus.FAILED:
                items.append(
                    ActivityItem(
                        at=a.updated_at,
                        kind="analysis",
                        analysis_id=a.id,
                        text=f"Analysis failed: {title}",
                        detail=a.error,
                    )
                )
            elif a.status in (AnalysisStatus.PENDING, AnalysisStatus.RUNNING):
                items.append(
                    ActivityItem(
                        at=a.updated_at,
                        kind="analysis",
                        analysis_id=a.id,
                        text=f"Analysing: {title}",
                    )
                )

        sends = await s.scalars(
            select(AuditLog)
            .where(
                AuditLog.tool.like("notify.%"),
                AuditLog.input["company_id"].astext == str(company_id),
                AuditLog.error.is_(None),
                AuditLog.created_at >= since,
            )
            .order_by(AuditLog.created_at.desc())
            .limit(5)
        )
        for sent in sends:
            channel = sent.tool.removeprefix("notify.").capitalize()
            n = (sent.input or {}).get("matches")
            items.append(
                ActivityItem(
                    at=sent.created_at,
                    kind="digest",
                    text=f"Daily digest sent by {channel}",
                    detail=f"{n} match{'' if n == 1 else 'es'}" if n is not None else None,
                )
            )

        edits = await s.scalars(
            select(AuditLog)
            .where(
                AuditLog.tool == "profile.update",
                AuditLog.input["company_id"].astext == str(company_id),
                AuditLog.created_at >= since,
            )
            .order_by(AuditLog.created_at.desc())
            .limit(5)
        )
        for edit in edits:
            fields = sorted((edit.input or {}).get("changes", {}))
            labels = [PROFILE_FIELD_LABELS.get(f, f.replace("_", " ")) for f in fields]
            items.append(
                ActivityItem(
                    at=edit.created_at,
                    kind="profile",
                    text="Company profile updated",
                    detail=", ".join(labels) or None,
                )
            )

    items.sort(key=lambda i: i.at, reverse=True)
    return items[:limit]


PROFILE_FIELD_LABELS = {
    "gstin": "GSTIN",
    "pan": "PAN",
    "udyam_no": "Udyam number",
    "msme_category": "MSME category",
    "state": "registered state",
    "net_worth": "net worth",
    "annual_turnover": "turnover",
    "founded_year": "year founded",
    "contact_name": "contact name",
    "name": "company name",
    "min_tender_value": "minimum tender value",
    "max_tender_value": "maximum tender value",
    "notify_email": "digest email",
    "telegram_chat_id": "Telegram chat",
}


@router.get("/{company_id}/analyses")
async def list_analyses(
    company_id: OwnCompany,
    sessions: Sessions,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AnalysisSummary]:
    async with sessions() as s:
        await _company(s, company_id)
        rows = await s.execute(
            select(Analysis, Tender)
            .join(Tender, Tender.id == Analysis.tender_id)
            .where(Analysis.company_id == company_id)
            .order_by(Analysis.created_at.desc())
            .limit(limit)
        )
        return [
            AnalysisSummary(
                id=a.id,
                tender_id=t.id,
                tender_title=t.title,
                organization=t.organization,
                value_estimate=t.value_estimate,
                bid_deadline=t.bid_deadline,
                status=a.status,
                recommendation=a.recommendation,
                score=a.score,
                headline=headline(a),
                decision=a.decision,
                created_at=a.created_at,
                updated_at=a.updated_at,
            )
            for a, t in rows.all()
        ]
