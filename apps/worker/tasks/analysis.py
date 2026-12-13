"""Run or resume a bid analysis in the worker.

Why the worker and not the API process: a run takes a minute or more of LLM
and MCP calls, must survive an API restart or deploy, and its resume can
come days later. The API only writes the request down and enqueues it; the
worker runs the graph, checkpoints to Postgres and publishes progress to a
Redis Stream that the API's SSE endpoint reads.

No automatic retries: a run makes paid LLM calls, and most failures (bad
tender, refusal) would fail the same way again. A redelivered task (worker
died mid-run, acks_late) is still safe: advance() continues from the last
checkpoint and skips input that was already applied.
"""

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.checkpoint import postgres_checkpointer
from agents.runner import AgentDeps, advance, save_analysis
from agents.state import HumanInput
from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import checkpoint_db_url, get_settings
from core.embeddings import Embedder, get_embedder
from core.events import EventBus, redis_event_bus
from core.llm import get_llm
from core.storage import ObjectStore, get_object_store
from db.models import Analysis
from db.models.enums import AnalysisStatus
from ingestion.fetchers.http import PoliteHttpClient
from ingestion.on_demand import TenderNotReadyError, ensure_tender_pdf
from ingestion.parsing.ocr import OcrEngine, TesseractOcr

log = logging.getLogger(__name__)


# The step name the web app shows for "download and read the tender PDF".
FETCH_STEP = "fetch_document"


async def prepare_tender(
    analysis_id: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    events: EventBus,
    *,
    http: PoliteHttpClient,
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
) -> bool:
    """Before a first run: get the tender's PDF if it has none. False = can't analyse.

    Failing here is not an exception for Celery: the analysis is marked failed
    with a reason the person can act on ("attach the PDF"), and that's final.
    """
    async with sessions() as session:
        row = await session.get(Analysis, analysis_id)
        if row is None:
            raise LookupError(f"analysis {analysis_id} not found")
        tender_id = row.tender_id

    async def started() -> None:
        await save_analysis(sessions, analysis_id, status=AnalysisStatus.RUNNING, error=None)
        await events.publish(
            analysis_id, "status", {"status": AnalysisStatus.RUNNING, "step": FETCH_STEP}
        )

    try:
        downloaded = await ensure_tender_pdf(
            sessions, tender_id, http=http, store=store, embedder=embedder, ocr=ocr,
            on_download=started,
        )  # fmt: skip
    except TenderNotReadyError as exc:
        await save_analysis(sessions, analysis_id, status=AnalysisStatus.FAILED, error=str(exc))
        await events.publish(analysis_id, "failed", {"error": str(exc)})
        return False
    if downloaded:
        await events.publish(analysis_id, "node", {"node": FETCH_STEP})
    return True


async def _advance(analysis_id: uuid.UUID, human: HumanInput | None) -> str:
    settings = get_settings()
    events = redis_event_bus(settings.redis_url, settings.events_ttl_s)
    try:
        async with (
            task_sessions() as sessions,
            postgres_checkpointer(checkpoint_db_url(settings), settings.checkpoint_schema) as saver,
        ):
            # A first run (no human input) may need the PDF downloaded first.
            if human is None:
                async with PoliteHttpClient(
                    settings.fetch_user_agent, settings.fetch_min_interval_s
                ) as http:
                    ready = await prepare_tender(
                        analysis_id, sessions, events, http=http, store=get_object_store(),
                        embedder=get_embedder(), ocr=TesseractOcr(settings.ocr_languages),
                    )  # fmt: skip
                if not ready:
                    return AnalysisStatus.FAILED.value
            deps = AgentDeps(
                llm=get_llm(),
                sessions=sessions,
                tender_mcp=settings.tender_mcp_url,
                company_mcp=settings.company_mcp_url,
                checkpointer=saver,
                events=events,
                extract_context_tokens=settings.extract_context_tokens,
            )
            outcome = await advance(analysis_id, deps, human)
    finally:
        await events.aclose()
    return outcome.status.value


# A hard ceiling so a hung provider call can't hold a worker forever.
@celery_app.task(name="advance_analysis", time_limit=1800)
def advance_analysis_task(analysis_id: str, human: dict[str, Any] | None = None) -> str:
    parsed = HumanInput.model_validate(human) if human is not None else None
    return asyncio.run(_advance(uuid.UUID(analysis_id), parsed))


async def _forget(thread_ids: list[str]) -> None:
    settings = get_settings()
    async with postgres_checkpointer(
        checkpoint_db_url(settings), settings.checkpoint_schema
    ) as saver:
        for thread_id in thread_ids:
            await saver.adelete_thread(thread_id)


# After a tender is deleted: its analyses are gone from our tables (FK cascade),
# but their checkpoints live in LangGraph's own schema and still hold the text.
@celery_app.task(name="forget_threads", autoretry_for=(Exception,), max_retries=3)
def forget_threads_task(thread_ids: list[str]) -> int:
    asyncio.run(_forget(thread_ids))
    return len(thread_ids)
