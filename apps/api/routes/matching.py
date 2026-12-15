"""Matching: trigger a run, see each run's funnel and cost, list matches.

POST /matching/runs                 run matching for a company now (202)
GET  /matching/runs                 recent runs: funnel counts, tokens, cost, baseline
GET  /matching/savings              totals: actual vs no-filter baseline
GET  /companies/{id}/matches        a company's scored matches, best first, each with the
                                    eligibility chip from its latest analysis (if any)
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, computed_field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.match_cost import saved_fraction
from apps.api.auth import CurrentUser, OwnCompany, check_company, refuse_in_demo
from apps.api.presenters import Eligibility, PdfStatus, eligibility
from apps.api.routes.tenders import pdf_statuses
from core.tasks import TaskQueue, get_task_queue
from db.models import Analysis, Company, Match, MatchRun, Tender
from db.models.enums import TenderSource, TenderStatus
from db.session import get_sessions

router = APIRouter(tags=["matching"])

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)]
Queue = Annotated[TaskQueue, Depends(get_task_queue)]


class StartMatching(BaseModel):
    company_id: uuid.UUID


class MatchingAccepted(BaseModel):
    company_id: uuid.UUID
    status: str = "queued"


class MatchRunView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_id: uuid.UUID
    status: str
    created_at: datetime
    duration_ms: int | None
    open_tenders: int
    after_filters: int
    after_embedding: int
    reranked: int
    matched: int
    model_name: str | None
    prompt_version: str | None
    llm_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal | None
    baseline_tokens_in: int
    baseline_tokens_out: int
    reference_model: str | None
    reference_cost_usd: Decimal | None
    baseline_reference_cost_usd: Decimal | None
    error: str | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def tokens_saved_fraction(self) -> float | None:
        return saved_fraction(
            self.tokens_in + self.tokens_out, self.baseline_tokens_in + self.baseline_tokens_out
        )


class Savings(BaseModel):
    runs: int
    tenders_considered: int  # sum of open tenders seen per run (the baseline's workload)
    tenders_sent_to_llm: int
    tokens: int
    baseline_tokens: int
    tokens_saved_fraction: float | None
    reference_model: str | None
    reference_cost_usd: Decimal | None
    baseline_reference_cost_usd: Decimal | None


class MatchView(BaseModel):
    tender_id: uuid.UUID
    source: TenderSource
    source_ref: str
    title: str
    organization: str | None
    location: str | None
    tender_status: TenderStatus
    pdf_status: PdfStatus
    bid_deadline: datetime | None
    value_estimate: Decimal | None
    embedding_score: float | None
    llm_score: float | None
    reason: str | None
    concerns: list[str]
    notified_at: datetime | None
    created_at: datetime
    eligibility: Eligibility


@router.post("/matching/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_matching(
    body: StartMatching, sessions: Sessions, queue: Queue, user: CurrentUser
) -> MatchingAccepted:
    check_company(user, body.company_id)
    # Each run makes up to MATCH_TOP_K LLM calls; the demo's matches come from
    # the daily scheduled run instead.
    refuse_in_demo(user, "Matching runs every day on its own for the demo account.")
    async with sessions() as s:
        if await s.get(Company, body.company_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No company {body.company_id}.")
    try:
        queue.enqueue_matching(body.company_id)
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Task queue unavailable.") from exc
    return MatchingAccepted(company_id=body.company_id)


@router.get("/matching/runs")
async def list_runs(
    sessions: Sessions,
    user: CurrentUser,
    company_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
) -> list[MatchRunView]:
    # Your company's runs only; naming another company is a 404.
    check_company(user, company_id or user.company_id)
    stmt = (
        select(MatchRun)
        # finished_at breaks ties: runs started in one transaction share created_at.
        .order_by(MatchRun.created_at.desc(), MatchRun.finished_at.desc().nulls_first())
        .limit(limit)
    )
    stmt = stmt.where(MatchRun.company_id == user.company_id)
    async with sessions() as s:
        return [MatchRunView.model_validate(r) for r in await s.scalars(stmt)]


@router.get("/matching/savings")
async def savings(
    sessions: Sessions, user: CurrentUser, company_id: uuid.UUID | None = None
) -> Savings:
    """Totals over your company's finished runs: what the cheap filters saved."""
    check_company(user, company_id or user.company_id)
    stmt = select(
        func.count(),
        func.coalesce(func.sum(MatchRun.open_tenders), 0),
        func.coalesce(func.sum(MatchRun.reranked), 0),
        func.coalesce(func.sum(MatchRun.tokens_in + MatchRun.tokens_out), 0),
        func.coalesce(func.sum(MatchRun.baseline_tokens_in + MatchRun.baseline_tokens_out), 0),
        func.sum(MatchRun.reference_cost_usd),
        func.sum(MatchRun.baseline_reference_cost_usd),
        func.max(MatchRun.reference_model),
    ).where(MatchRun.status.in_(("completed", "partial")))
    stmt = stmt.where(MatchRun.company_id == user.company_id)
    async with sessions() as s:
        runs, considered, sent, tokens, base, ref, base_ref, model = (await s.execute(stmt)).one()
    return Savings(
        runs=runs,
        tenders_considered=considered,
        tenders_sent_to_llm=sent,
        tokens=tokens,
        baseline_tokens=base,
        tokens_saved_fraction=saved_fraction(tokens, base),
        reference_model=model,
        reference_cost_usd=ref,
        baseline_reference_cost_usd=base_ref,
    )


@router.get("/companies/{company_id}/matches")
async def company_matches(
    company_id: OwnCompany,
    sessions: Sessions,
    min_score: Annotated[int, Query(ge=0, le=100)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[MatchView]:
    async with sessions() as s:
        if await s.get(Company, company_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No company {company_id}.")
        rows = await s.execute(
            select(Match, Tender)
            .join(Tender, Tender.id == Match.tender_id)
            .where(Match.company_id == company_id, func.coalesce(Match.llm_score, 0) >= min_score)
            .order_by(Match.llm_score.desc().nulls_last(), Match.embedding_score.desc())
            .limit(limit)
        )
        pairs = rows.all()
        # Latest analysis per tender, for the eligibility chip (one query).
        latest: dict[uuid.UUID, Analysis] = {}
        if pairs:
            analyses = await s.scalars(
                select(Analysis)
                .where(
                    Analysis.company_id == company_id,
                    Analysis.tender_id.in_([t.id for _, t in pairs]),
                )
                .order_by(Analysis.created_at.desc())
            )
            for a in analyses:
                latest.setdefault(a.tender_id, a)
        pdfs = await pdf_statuses(s, [t.id for _, t in pairs])
        return [
            MatchView(
                tender_id=t.id,
                source=t.source,
                source_ref=t.source_ref,
                title=t.title,
                organization=t.organization,
                location=t.location,
                tender_status=t.status,
                pdf_status=pdfs[t.id],
                bid_deadline=t.bid_deadline,
                value_estimate=t.value_estimate,
                embedding_score=m.embedding_score,
                llm_score=m.llm_score,
                reason=m.llm_reason,
                concerns=list(m.concerns or []),
                notified_at=m.notified_at,
                created_at=m.created_at,
                eligibility=eligibility(latest.get(t.id)),
            )
            for m, t in pairs
        ]
