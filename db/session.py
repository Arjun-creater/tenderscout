"""Async engine + session factory."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from core.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    # pool_pre_ping: drop dead connections after a Postgres restart instead of
    # failing the first request.
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay readable after commit, which async
    # code needs (lazy refresh would require an implicit await).
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with get_sessionmaker()() as session:
        yield session


def get_sessions() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency: the session factory, for endpoints that need several
    short transactions (or a session inside a streaming response, which
    outlives a per-request session)."""
    return get_sessionmaker()
