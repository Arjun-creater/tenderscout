"""Daily matching and digest tasks (scheduled by beat, see celery_app.py).

    12:45 IST  match_all_companies -> one run_matching task per company
    13:15 IST  send_digests

Fan-out per company: one company's failure (or slow LLM call) doesn't hold
up the others, and the worker pool runs them in parallel. No automatic
retries on run_matching: it spends LLM tokens, and the next day's run picks
up anything missed (unscored tenders are never excluded).
"""

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy import select

from agents.match_runner import MatchSettings, run_matching
from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import get_settings
from core.embeddings import get_embedder
from core.llm import get_llm
from db.models import Company
from ingestion.listing import ensure_listing_embeddings
from notifications.digest import build_channels, send_digests

log = logging.getLogger(__name__)


async def _prepare() -> list[str]:
    async with task_sessions() as sessions:
        # Before matching: every tender needs a listing vector to be screened.
        await ensure_listing_embeddings(sessions, get_embedder())
        async with sessions() as session:
            return [str(c) for c in await session.scalars(select(Company.id).order_by(Company.id))]


@celery_app.task(name="match_all_companies")
def match_all_companies_task() -> int:
    company_ids = asyncio.run(_prepare())
    for cid in company_ids:
        celery_app.send_task("run_matching", args=[cid])
    return len(company_ids)


async def _run(company_id: uuid.UUID) -> dict[str, Any]:
    s = get_settings()
    async with task_sessions() as sessions:
        out = await run_matching(
            company_id,
            llm=get_llm(),
            sessions=sessions,
            tender_mcp=s.tender_mcp_url,
            company_mcp=s.company_mcp_url,
            settings=MatchSettings.from_settings(s),
        )
    r = out.run
    return {
        "run_id": str(r.id),
        "status": r.status,
        "funnel": [r.open_tenders, r.after_filters, r.after_embedding, r.reranked, r.matched],
        "tokens": r.tokens_in + r.tokens_out,
        "baseline_tokens": r.baseline_tokens_in + r.baseline_tokens_out,
    }


@celery_app.task(name="run_matching", time_limit=600)
def run_matching_task(company_id: str) -> dict[str, Any]:
    return asyncio.run(_run(uuid.UUID(company_id)))


async def _digests() -> list[dict[str, Any]]:
    s = get_settings()
    async with task_sessions() as sessions:
        results = await send_digests(
            sessions,
            build_channels(s),
            min_score=s.digest_min_score,
            max_items=s.digest_max_items,
            app_url=s.app_base_url,
        )
    return [
        {"company_id": str(r.company_id), "items": r.items, "status": r.status} for r in results
    ]


@celery_app.task(name="send_digests", time_limit=600)
def send_digests_task() -> list[dict[str, Any]]:
    return asyncio.run(_digests())
