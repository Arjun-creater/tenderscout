"""Running async code inside (synchronous) Celery tasks.

Each task calls asyncio.run(), which creates a fresh event loop. asyncpg
connections and httpx clients are bound to the loop that created them, so a
process-wide engine reused across tasks fails with "attached to a different
loop". Instead each task run gets its own engine with NullPool (no pooled
connections outliving the loop) and disposes it at the end. Connection setup
costs a few ms, which is noise next to parsing a PDF.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core.config import get_settings


@asynccontextmanager
async def task_sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
