"""Demo mode: keep the shared demo account fresh for the next visitor.

Every visitor of "Try the demo" acts as the same account (settings.demo_email).
What they leave behind, uploaded tenders and analyses, is removed once it is
older than settings.demo_keep_hours. Pinned analyses (scripts/demo.py), the
finished examples every visitor should see, stay, and so does any upload one
of them is about.

Hourly rather than nightly: the live demo may run on a computer that sleeps
at night, and Celery beat doesn't catch up on missed runs. Each pass only
removes what has aged out, so running it often changes nothing else.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.accounts import normalize_email
from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import get_settings
from core.storage import ObjectStore, get_object_store
from db.models import Analysis, Tender, TenderDocument, User

log = logging.getLogger(__name__)


@dataclass
class DemoCleanup:
    tenders: int = 0
    analyses: int = 0
    threads: list[str] = field(default_factory=list)  # LangGraph checkpoints to forget


async def clean_demo(
    sessions: async_sessionmaker[AsyncSession], store: ObjectStore, at: datetime | None = None
) -> DemoCleanup | None:
    """Remove the demo account's aged-out uploads and unpinned analyses.
    None when demo mode is off or its account doesn't exist."""
    s = get_settings()
    if not s.demo_email:
        return None
    cutoff = (at or datetime.now(UTC)) - timedelta(hours=s.demo_keep_hours)
    out = DemoCleanup()
    async with sessions() as db:
        company_id = await db.scalar(
            select(User.company_id).where(User.email == normalize_email(s.demo_email))
        )
        if company_id is None:
            return None

        # Visitors' uploads, unless a pinned example is about one of them.
        pinned_here = exists().where(Analysis.tender_id == Tender.id, Analysis.pinned.is_(True))
        tender_ids = list(
            await db.scalars(
                select(Tender.id).where(
                    Tender.owner_company_id == company_id,
                    Tender.created_at < cutoff,
                    ~pinned_here,
                )
            )
        )
        keys = list(
            await db.scalars(
                select(TenderDocument.file_key).where(TenderDocument.tender_id.in_(tender_ids))
            )
        )
        old_analyses = (
            Analysis.company_id == company_id,
            Analysis.pinned.is_(False),
            Analysis.created_at < cutoff,
        )
        gone = Analysis.tender_id.in_(tender_ids) | (Analysis.created_at < cutoff)
        out.threads = [
            t
            for t in await db.scalars(
                select(Analysis.thread_id).where(
                    Analysis.company_id == company_id, Analysis.pinned.is_(False), gone
                )
            )
            if t
        ]
        # SQL DELETEs: ON DELETE CASCADE takes documents, chunks, matches and
        # flags with each tender (as in DELETE /tenders/{id}).
        removed = await db.execute(delete(Analysis).where(*old_analyses).returning(Analysis.id))
        out.analyses = len(removed.all())
        if tender_ids:
            await db.execute(delete(Tender).where(Tender.id.in_(tender_ids)))
            out.tenders = len(tender_ids)
        await db.commit()
    # After the commit: a crash in between leaves an orphan file, never a row
    # pointing at a missing one.
    for key in keys:
        await store.delete(key)
    return out


async def _clean() -> DemoCleanup | None:
    async with task_sessions() as sessions:
        return await clean_demo(sessions, get_object_store())


@celery_app.task(name="clean_demo")
def clean_demo_task() -> dict[str, int] | None:
    out = asyncio.run(_clean())
    if out is None:
        return None
    if out.threads:
        # Checkpoints live in LangGraph's own schema; that task owns the saver.
        celery_app.send_task("forget_threads", args=[out.threads])
    if out.tenders or out.analyses:
        log.info("demo cleanup: %d uploads, %d analyses removed", out.tenders, out.analyses)
    return {"tenders": out.tenders, "analyses": out.analyses, "threads": len(out.threads)}
