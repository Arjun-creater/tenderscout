import asyncio
import logging
from typing import Any

from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import get_settings
from core.storage import get_object_store
from ingestion.fetchers.base import get_fetcher_class
from ingestion.fetchers.http import PoliteHttpClient
from ingestion.fetchers.runner import run_fetcher
from ingestion.lifecycle import close_expired_tenders

log = logging.getLogger(__name__)

MAX_DOCUMENTS_PER_RUN = 20


async def _fetch(source: str) -> dict[str, Any]:
    s = get_settings()
    async with (
        PoliteHttpClient(s.fetch_user_agent, s.fetch_min_interval_s) as http,
        task_sessions() as sessions,
    ):
        closed = await close_expired_tenders(sessions)
        fetcher = get_fetcher_class(source)(http)
        stats = await run_fetcher(
            fetcher, sessions, get_object_store(), s.fetch_max_pages, MAX_DOCUMENTS_PER_RUN
        )
    # Enqueue only after the document rows are committed (run_fetcher commits
    # each one), so the ingest task can always find its row.
    for doc_id in stats.documents_new:
        celery_app.send_task("ingest_document", args=[str(doc_id)])
    return {
        "source": source,
        "tenders_closed": closed,
        "listings_seen": stats.listings_seen,
        "tenders_new": stats.tenders_new,
        "tenders_updated": stats.tenders_updated,
        "documents_queued": len(stats.documents_new),
        "stopped_early": stats.stopped_early,
        "errors": stats.errors[:20],
    }


@celery_app.task(name="fetch_tenders")
def fetch_tenders_task(source: str) -> dict[str, Any]:
    # No automatic retry: a failed daily fetch just waits for tomorrow's run,
    # rather than hammering a portal that may be down or rate-limiting us.
    result = asyncio.run(_fetch(source))
    log.info("fetch finished: %s", result)
    return result


async def _close_expired() -> int:
    async with task_sessions() as sessions:
        return await close_expired_tenders(sessions)


@celery_app.task(name="close_expired_tenders")
def close_expired_tenders_task() -> int:
    closed = asyncio.run(_close_expired())
    log.info("closed %d tenders past their deadline", closed)
    return closed
