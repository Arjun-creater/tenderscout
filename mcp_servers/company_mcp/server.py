"""company-mcp: the bidder's profile, documents and track record.

Three read-only tools and one write tool (flag_missing_document), which is
idempotent: flagging the same missing document twice returns the open flag.
"""

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import (
    Analysis,
    Company,
    CompanyDocument,
    DocumentFlag,
    Match,
    PastProject,
    Tender,
)
from db.models.enums import ClientType, CompanyDocType, FlagStatus
from mcp_servers.common.audit import Auditor
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.schemas import (
    CompanyDocumentInfo,
    CompanyDocumentsResult,
    CompanyProfile,
    DocumentStatus,
    FinancialYearTurnover,
    FlagResult,
    MatchHistory,
    PastProjectInfo,
    PastProjectsResult,
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
# Writes a row, but repeating the call has no further effect and nothing is deleted.
FLAG_WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
FY_PATTERN = re.compile(r"^\d{4}-\d{2}$")

INSTRUCTIONS = """\
The bidding company's own data: profile and turnover, documents/certificates with
expiry, and past projects. When checking a tender, call list_documents with
valid_on set to the tender's bid deadline (a certificate valid today may expire
before then). Use flag_missing_document when a required document is absent or expired."""


def create_server(deps: ServerDeps) -> MCPServer:
    mcp = MCPServer("company-mcp", instructions=INSTRUCTIONS, version="0.1.0")
    audited = Auditor(deps.sessions, "company-mcp")

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_profile(ctx: Context, company_id: uuid.UUID) -> CompanyProfile:
        """Company profile: registrations (GSTIN, PAN, Udyam), MSME category,
        turnover per financial year with the average of the last 3 FYs, net
        worth, sectors and operating states."""
        async with deps.sessions() as session:
            company = await _get_company_or_error(session, company_id)
            doc_count = await _count(session, CompanyDocument.company_id == company_id)
            project_count = await _count(session, PastProject.company_id == company_id)
            flags = await _count(
                session,
                DocumentFlag.company_id == company_id,
                DocumentFlag.status == FlagStatus.OPEN,
            )
        years = turnover_by_year(company.annual_turnover)
        latest = years[:3]
        average = (
            (sum((y.turnover for y in latest), Decimal(0)) / len(latest)).quantize(Decimal("0.01"))
            if latest
            else None
        )
        note = None
        if len(latest) < 3:
            note = (
                f"Only {len(latest)} financial year(s) on record; average uses what is available."
            )
        return CompanyProfile(
            company_id=company.id,
            name=company.name,
            gstin=company.gstin,
            pan=company.pan,
            udyam_no=company.udyam_no,
            msme_category=company.msme_category,
            state=company.state,
            operating_states=company.operating_states,
            sectors=company.sectors,
            keywords=company.keywords,
            annual_turnover=years,
            average_turnover_last_3_fy=average,
            turnover_years_used=[y.financial_year for y in latest],
            turnover_note=note,
            net_worth=company.net_worth,
            min_tender_value=company.min_tender_value,
            max_tender_value=company.max_tender_value,
            document_count=doc_count,
            past_project_count=project_count,
            open_flag_count=flags,
        )

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def list_documents(
        ctx: Context,
        company_id: uuid.UUID,
        doc_type: CompanyDocType | None = None,
        valid_on: Annotated[
            date | None,
            Field(
                description="Judge validity on this date (use the bid deadline). Default: today."
            ),
        ] = None,
    ) -> CompanyDocumentsResult:
        """The company's documents and certificates, each marked valid / expired /
        no_expiry relative to valid_on, with days until expiry."""
        on = valid_on or datetime.now(UTC).date()  # UTC, like the API
        async with deps.sessions() as session:
            await _get_company_or_error(session, company_id)
            stmt = select(CompanyDocument).where(CompanyDocument.company_id == company_id)
            if doc_type:
                stmt = stmt.where(CompanyDocument.doc_type == doc_type)
            docs = await session.scalars(stmt.order_by(CompanyDocument.doc_type))
            items = [
                CompanyDocumentInfo(
                    document_id=d.id,
                    doc_type=d.doc_type,
                    title=d.title,
                    issued_on=d.issued_on,
                    valid_until=d.valid_until,
                    status=document_status(d.valid_until, on),
                    days_until_expiry=(d.valid_until - on).days if d.valid_until else None,
                )
                for d in docs
            ]
        return CompanyDocumentsResult(company_id=company_id, valid_on=on, documents=items)

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_past_projects(
        ctx: Context,
        company_id: uuid.UUID,
        client_type: ClientType | None = None,
        government_only: Annotated[
            bool, Field(description="Only central/state govt and PSU clients.")
        ] = False,
        min_value: Annotated[Decimal | None, Field(ge=0, description="INR")] = None,
        completed_after: Annotated[
            date | None, Field(description="e.g. 3 years before the bid deadline.")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> PastProjectsResult:
        """Past projects for experience criteria ("N similar works of value X
        in the last Y years"), with client type and completion-certificate status."""
        async with deps.sessions() as session:
            await _get_company_or_error(session, company_id)
            stmt = select(PastProject).where(PastProject.company_id == company_id)
            if client_type:
                stmt = stmt.where(PastProject.client_type == client_type)
            if government_only:
                stmt = stmt.where(PastProject.client_type != ClientType.PRIVATE)
            if min_value is not None:
                stmt = stmt.where(PastProject.value >= min_value)
            if completed_after:
                stmt = stmt.where(PastProject.end_date >= completed_after)
            rows = list(
                await session.scalars(
                    stmt.order_by(PastProject.end_date.desc().nulls_last()).limit(limit)
                )
            )
        projects = [
            PastProjectInfo(
                project_id=p.id,
                title=p.title,
                client_name=p.client_name,
                client_type=p.client_type,
                is_government=p.client_type is not ClientType.PRIVATE,
                value=p.value,
                start_date=p.start_date,
                end_date=p.end_date,
                description=p.description,
                has_completion_certificate=bool(p.completion_cert_key),
            )
            for p in rows
        ]
        return PastProjectsResult(
            company_id=company_id,
            projects=projects,
            total_value=sum((p.value for p in projects), Decimal(0)),
        )

    @mcp.tool(annotations=FLAG_WRITE)
    @audited
    async def flag_missing_document(
        ctx: Context,
        company_id: uuid.UUID,
        doc_type: CompanyDocType,
        reason: Annotated[
            str,
            Field(
                min_length=5,
                max_length=1000,
                description="Why it's needed, citing the tender clause/page if relevant.",
            ),
        ],
        tender_id: uuid.UUID | None = None,
        analysis_id: uuid.UUID | None = None,
    ) -> FlagResult:
        """Record that the company lacks a document (or has only an expired one)
        so a person can arrange it. Idempotent: if an open flag already exists
        for this company + tender + document type, returns it unchanged."""
        async with deps.sessions() as session, session.begin():
            await _get_company_or_error(session, company_id)
            if tender_id and await session.get(Tender, tender_id) is None:
                raise ToolError(f"No tender with id {tender_id}.")
            if analysis_id and await session.get(Analysis, analysis_id) is None:
                raise ToolError(f"No analysis with id {analysis_id}.")

            # ON CONFLICT targets the partial unique index on open flags, so the
            # check-and-insert is atomic even if two agents flag at once.
            inserted = await session.scalar(
                insert(DocumentFlag)
                .values(
                    id=uuid.uuid4(),
                    company_id=company_id,
                    tender_id=tender_id,
                    analysis_id=analysis_id,
                    doc_type=doc_type,
                    reason=reason,
                )
                .on_conflict_do_nothing(
                    index_elements=["company_id", "tender_id", "doc_type"],
                    index_where=DocumentFlag.status == FlagStatus.OPEN,
                )
                .returning(DocumentFlag.id)
            )
            if inserted is not None:
                return _flag(inserted, "created", company_id, tender_id, doc_type)
            existing = await session.scalar(
                select(DocumentFlag.id).where(
                    DocumentFlag.company_id == company_id,
                    DocumentFlag.tender_id.is_not_distinct_from(tender_id),
                    DocumentFlag.doc_type == doc_type,
                    DocumentFlag.status == FlagStatus.OPEN,
                )
            )
        assert existing is not None  # the conflict proves an open flag exists
        return _flag(existing, "already_open", company_id, tender_id, doc_type)

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_match_history(ctx: Context, company_id: uuid.UUID) -> MatchHistory:
        """Tenders the matching agent has already scored for this company.

        Matching skips these, so each daily run only pays the LLM for new
        tenders. A tender whose rerank failed (no LLM score) is not listed,
        so it is retried next run.
        """
        async with deps.sessions() as session:
            await _get_company_or_error(session, company_id)
            ids = await session.scalars(
                select(Match.tender_id)
                .where(Match.company_id == company_id, Match.llm_score.is_not(None))
                .order_by(Match.created_at)
            )
            return MatchHistory(company_id=company_id, scored_tender_ids=list(ids))

    return mcp


# --- helpers (pure functions are public so they can be unit-tested) -----------


def turnover_by_year(raw: dict[str, Any]) -> list[FinancialYearTurnover]:
    """Parse {"2024-25": "12500000.00", ...}, newest first; ignore malformed keys."""
    years = [
        FinancialYearTurnover(financial_year=fy, turnover=Decimal(str(value)))
        for fy, value in raw.items()
        if FY_PATTERN.match(fy) and value is not None
    ]
    return sorted(years, key=lambda y: y.financial_year, reverse=True)


def document_status(valid_until: date | None, on: date) -> DocumentStatus:
    if valid_until is None:
        return "no_expiry"
    return "valid" if valid_until >= on else "expired"


async def _get_company_or_error(session: AsyncSession, company_id: uuid.UUID) -> Company:
    company = await session.get(Company, company_id)
    if company is None:
        raise ToolError(f"No company with id {company_id}.")
    return company


async def _count(session: AsyncSession, *where: Any) -> int:
    return int(await session.scalar(select(func.count()).where(*where)) or 0)


def _flag(
    flag_id: uuid.UUID,
    status: Any,
    company_id: uuid.UUID,
    tender_id: uuid.UUID | None,
    doc_type: CompanyDocType,
) -> FlagResult:
    return FlagResult(
        flag_id=flag_id,
        status=status,
        company_id=company_id,
        tender_id=tender_id,
        doc_type=doc_type,
    )
