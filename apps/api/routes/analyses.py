"""Bid analyses: start one, watch it (SSE), ask questions, decide.

    POST /analyses                      start (202; the worker runs it)
    GET  /analyses/{id}                 everything known so far
    GET  /analyses/{id}/events          live progress, Server-Sent Events
    POST /analyses/{id}/questions       ask about the tender while deciding (202)
    POST /analyses/{id}/decision        bid / no_bid (202; bid drafts the documents)

The API never runs the graph. It validates, records the request in Postgres,
and enqueues a worker task; results arrive over SSE and in GET.

Concurrency: questions and decisions are only accepted while the analysis is
`awaiting_decision`, and accepting one moves it to `running` in the same
transaction, under a row lock (SELECT ... FOR UPDATE). So two clicks on
"bid", or a question racing a decision, can't both reach the graph: the
second gets 409.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.runner import create_analysis
from agents.state import HumanInput
from apps.api.auth import (
    CurrentUser,
    Principal,
    can_see,
    check_company,
    daily_limit,
    refuse_in_demo,
)
from apps.api.presenters import headline, pdf_status
from core.config import get_settings, llm_model
from core.events import TERMINAL_EVENTS, EventBus, get_event_bus
from core.tasks import TaskQueue, get_task_queue
from db.models import Analysis, AuditLog, Company, Tender, TenderDocument
from db.models.enums import AnalysisStatus, HumanDecision, Recommendation
from db.session import get_sessions
from ingestion.fetchers.base import UPLOAD_IT, public_document_url

router = APIRouter(prefix="/analyses", tags=["analyses"])

Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)]
Queue = Annotated[TaskQueue, Depends(get_task_queue)]
Bus = Annotated[EventBus, Depends(get_event_bus)]
Text = Annotated[str, StringConstraints(strip_whitespace=True)]

# How long one SSE read waits for new events before re-checking the DB status.
SSE_BLOCK_MS = 10_000

NOT_ANALYSABLE = {
    "none": "This tender has no PDF, and its portal doesn't let us download it. " + UPLOAD_IT,
    "processing": "The tender's PDF is still being read. Try again in a minute.",
    "failed": "The tender's PDF couldn't be read. " + UPLOAD_IT,
    "rejected": "The uploaded PDF doesn't look like a tender. Upload the tender document, "
    'or choose "Analyse anyway" if it is one.',
}

SETTLED_EVENT = {
    AnalysisStatus.AWAITING_DECISION: "awaiting_decision",
    AnalysisStatus.COMPLETED: "completed",
    AnalysisStatus.FAILED: "failed",
}


async def _check_daily_limit(
    sessions: async_sessionmaker[AsyncSession], user: Principal, kind: str
) -> None:
    """Cap LLM work per company per rolling 24 hours (settings.max_*_per_day).

    Analyses and questions spend a quota every company shares (free-tier LLM
    calls), so one account must not be able to use it all. Counted from the
    rows the work leaves behind, so the cap needs no extra store.
    """
    company_id = user.company_id
    limit = daily_limit(user, kind)
    since = datetime.now(UTC) - timedelta(days=1)
    if kind == "analyses":
        stmt = select(func.count()).where(
            Analysis.company_id == company_id, Analysis.created_at >= since
        )
    else:
        stmt = (
            select(func.count())
            .select_from(AuditLog)
            .join(Analysis, Analysis.id == AuditLog.analysis_id)
            .where(
                Analysis.company_id == company_id,
                AuditLog.tool == "human.question",
                AuditLog.created_at >= since,
            )
        )
    async with sessions() as db:
        used = await db.scalar(stmt) or 0
    if used >= limit:
        detail = (
            f"The demo account has used today's {limit} {kind}, shared by every visitor. "
            "Open one of the finished analyses, or sign up free to run your own."
            if user.is_demo
            else f"Your company has used today's {limit} {kind}. "
            "The limit resets 24 hours after each one; try again later."
        )
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail)


PINNED_EXAMPLE = (
    "This is a finished example kept for every demo visitor, so it can't be changed. "
    "Analyse another tender to try the decision and questions yourself."
)


async def _refuse_pinned_in_demo(
    sessions: async_sessionmaker[AsyncSession], analysis_id: uuid.UUID, user: Principal
) -> None:
    """The demo's pinned examples (scripts/demo.py) stay as they are for the next visitor."""
    if user.is_demo:
        async with sessions() as s:
            if await s.scalar(select(Analysis.pinned).where(Analysis.id == analysis_id)):
                refuse_in_demo(user, PINNED_EXAMPLE)


class StartAnalysis(BaseModel):
    tender_id: uuid.UUID
    company_id: uuid.UUID


class Accepted(BaseModel):
    analysis_id: uuid.UUID
    status: AnalysisStatus
    events_url: str


class QuestionIn(BaseModel):
    question: Annotated[Text, Field(min_length=3, max_length=1000)]
    asked_by: Annotated[Text, Field(max_length=255)] | None = None


class QuestionAccepted(Accepted):
    question_id: str


class DecisionIn(BaseModel):
    decision: HumanDecision
    # Free text until Phase 8 adds authentication; then it comes from the user.
    decided_by: Annotated[Text, Field(min_length=1, max_length=255)]
    note: Annotated[Text, Field(max_length=2000)] | None = None


class AnalysisView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_id: uuid.UUID
    tender_id: uuid.UUID
    status: AnalysisStatus
    model_name: str
    prompt_version: str
    recommendation: Recommendation | None
    score: float | None
    summary: str | None
    reasons: list[str]
    requirements: list[dict[str, Any]]
    check_results: list[dict[str, Any]]
    risks: list[dict[str, Any]]
    missing_documents: list[dict[str, Any]]
    qa: list[dict[str, Any]]
    checklist: list[dict[str, Any]]
    drafts: list[dict[str, Any]]
    decision: HumanDecision | None
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime
    headline: str | None = Field(
        default=None, description="What to do, in one line (apps/api/presenters.py)."
    )


def _events_url(analysis_id: uuid.UUID) -> str:
    return f"/analyses/{analysis_id}/events"


def _not_found(analysis_id: uuid.UUID) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"No analysis {analysis_id}.")


async def _owned(analysis_id: uuid.UUID, sessions: Sessions, user: CurrentUser) -> uuid.UUID:
    """The `{analysis_id}` path parameter, once it is known to be the user's
    company's. A dependency, so the 404 comes before any work (or an event
    stream) starts. Someone else's analysis is a 404 too, not a 403."""
    async with sessions() as s:
        company_id = await s.scalar(select(Analysis.company_id).where(Analysis.id == analysis_id))
    if company_id is None or company_id != user.company_id:
        raise _not_found(analysis_id)
    return analysis_id


OwnAnalysis = Annotated[uuid.UUID, Depends(_owned)]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_analysis(
    body: StartAnalysis, sessions: Sessions, queue: Queue, user: CurrentUser
) -> Accepted:
    check_company(user, body.company_id)
    await _check_daily_limit(sessions, user, "analyses")
    async with sessions() as s:
        tender = await s.get(Tender, body.tender_id)
        if tender is None or not can_see(user, tender):  # another company's upload: 404
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No tender {body.tender_id}.")
        if await s.get(Company, body.company_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No company {body.company_id}.")
        pdf = pdf_status(
            list(
                await s.scalars(
                    select(TenderDocument.parse_status).where(
                        TenderDocument.tender_id == body.tender_id
                    )
                )
            ),
            downloadable=public_document_url(tender.source, tender.source_url) is not None,
        )
    # "available": the worker downloads the PDF from the portal before the agents run.
    if pdf not in ("parsed", "available"):
        # The agents read the tender's text, so there must be a parsed PDF.
        # Each case needs a different action from the person, so say which.
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_ANALYSABLE[pdf])
    analysis = await create_analysis(
        sessions,
        company_id=body.company_id,
        tender_id=body.tender_id,
        model_name=llm_model(get_settings()),
    )
    try:
        queue.enqueue_analysis(analysis.id)
    except Exception as exc:
        await _set(
            sessions, analysis.id, status=AnalysisStatus.FAILED, error="Could not queue the run."
        )
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Task queue unavailable.") from exc
    return Accepted(
        analysis_id=analysis.id, status=AnalysisStatus.PENDING, events_url=_events_url(analysis.id)
    )


@router.get("/{analysis_id}")
async def get_analysis(analysis_id: OwnAnalysis, sessions: Sessions) -> AnalysisView:
    async with sessions() as s:
        row = await s.get(Analysis, analysis_id)
    if row is None:
        raise _not_found(analysis_id)
    return AnalysisView.model_validate(row).model_copy(update={"headline": headline(row)})


async def _accept_input(
    sessions: async_sessionmaker[AsyncSession],
    analysis_id: uuid.UUID,
    *,
    tool: str,
    audit_input: dict[str, Any],
    **changes: Any,
) -> None:
    """Move awaiting_decision -> running under a row lock, with an audit row."""
    async with sessions() as s, s.begin():
        row = await s.get(Analysis, analysis_id, with_for_update=True)
        if row is None:
            raise _not_found(analysis_id)
        if row.status is not AnalysisStatus.AWAITING_DECISION:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"The analysis is {row.status}, not awaiting a decision.",
            )
        row.status = AnalysisStatus.RUNNING
        for key, value in changes.items():
            setattr(row, key, value)
        # Human actions are audited like tool calls: who did what, when.
        s.add(
            AuditLog(
                analysis_id=analysis_id,
                run_id=row.thread_id,
                node="human_decision",
                tool=tool,
                input=audit_input,
                output_summary="accepted",
            )
        )


async def _set(
    sessions: async_sessionmaker[AsyncSession], analysis_id: uuid.UUID, **values: Any
) -> None:
    async with sessions() as s, s.begin():
        row = await s.get(Analysis, analysis_id)
        if row is not None:
            for key, value in values.items():
                setattr(row, key, value)


async def _enqueue_or_revert(
    sessions: async_sessionmaker[AsyncSession],
    queue: TaskQueue,
    analysis_id: uuid.UUID,
    human: HumanInput,
    revert: dict[str, Any],
) -> None:
    try:
        queue.enqueue_analysis(analysis_id, human.model_dump(mode="json"))
    except Exception as exc:
        # Nothing will run: put the analysis back so the person can retry.
        await _set(sessions, analysis_id, status=AnalysisStatus.AWAITING_DECISION, **revert)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Task queue unavailable.") from exc


@router.post("/{analysis_id}/questions", status_code=status.HTTP_202_ACCEPTED)
async def ask_question(
    analysis_id: OwnAnalysis,
    body: QuestionIn,
    sessions: Sessions,
    queue: Queue,
    user: CurrentUser,
) -> QuestionAccepted:
    await _refuse_pinned_in_demo(sessions, analysis_id, user)
    await _check_daily_limit(sessions, user, "questions")
    question_id = str(uuid.uuid4())
    await _accept_input(
        sessions,
        analysis_id,
        tool="human.question",
        # Sizes, not text: the question and its answer are stored in analyses.qa.
        audit_input={
            "question_id": question_id,
            "question_chars": len(body.question),
            "by": body.asked_by,
        },
    )
    human = HumanInput(
        action="question", question=body.question, question_id=question_id, by=body.asked_by
    )
    await _enqueue_or_revert(sessions, queue, analysis_id, human, revert={})
    return QuestionAccepted(
        analysis_id=analysis_id,
        status=AnalysisStatus.RUNNING,
        events_url=_events_url(analysis_id),
        question_id=question_id,
    )


@router.post("/{analysis_id}/decision", status_code=status.HTTP_202_ACCEPTED)
async def submit_decision(
    analysis_id: OwnAnalysis, body: DecisionIn, sessions: Sessions, queue: Queue, user: CurrentUser
) -> Accepted:
    await _refuse_pinned_in_demo(sessions, analysis_id, user)
    await _accept_input(
        sessions,
        analysis_id,
        tool="human.decision",
        audit_input={
            "decision": body.decision,
            "by": body.decided_by,
            "note_chars": len(body.note or ""),
        },
        # Recorded now, not when the worker finishes: the person's decision
        # stands even if drafting the documents fails afterwards.
        decision=body.decision,
        decided_by=body.decided_by,
        decision_note=body.note,
        decided_at=datetime.now(UTC),
    )
    human = HumanInput(action=body.decision.value, by=body.decided_by, note=body.note)
    revert = {"decision": None, "decided_by": None, "decision_note": None, "decided_at": None}
    await _enqueue_or_revert(sessions, queue, analysis_id, human, revert)
    return Accepted(
        analysis_id=analysis_id, status=AnalysisStatus.RUNNING, events_url=_events_url(analysis_id)
    )


async def _status(
    sessions: async_sessionmaker[AsyncSession], analysis_id: uuid.UUID
) -> Analysis | None:
    async with sessions() as s:
        return await s.get(Analysis, analysis_id)


@router.get("/{analysis_id}/events", response_class=EventSourceResponse)
async def stream_events(
    analysis_id: OwnAnalysis,
    sessions: Sessions,
    bus: Bus,
    last_event_id: Annotated[str | None, Header()] = None,
) -> AsyncIterator[ServerSentEvent]:
    """Replay events after Last-Event-ID, then follow live ones.

    The stream ends when the run settles (awaiting_decision, completed or
    failed): the browser should close its EventSource on those events (or it
    will reconnect, get the same status again and be closed again). After a
    decision or question, open the stream again with the last event id.
    If the events have expired from Redis, the current status from Postgres
    is sent instead, so a client is never left waiting on a finished run.
    """
    cursor = last_event_id
    settled = False
    while True:
        batch = await bus.read(analysis_id, cursor)
        if not batch:
            if settled:
                return
            row = await _status(sessions, analysis_id)
            if row is not None and row.status in SETTLED_EVENT:
                yield ServerSentEvent(
                    event=SETTLED_EVENT[row.status], data={"status": row.status, "error": row.error}
                )
                return
            batch = await bus.read(analysis_id, cursor, block_ms=SSE_BLOCK_MS)
            if not batch:
                continue  # FastAPI sends a keep-alive comment while we wait
        for e in batch:
            yield ServerSentEvent(event=e.event, data=e.data, id=e.id)
            cursor = e.id
        settled = batch[-1].event in TERMINAL_EVENTS
