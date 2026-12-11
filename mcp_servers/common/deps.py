"""What an MCP server needs from the outside world, injected at construction.

create_server(deps) in each server takes this object, so tests pass the test
DB + FakeEmbedder and production passes real ones. No tool reaches for a
global engine or client.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from core.config import get_settings
from core.embeddings import Embedder, get_embedder


@dataclass(frozen=True)
class ServerDeps:
    sessions: async_sessionmaker[AsyncSession]
    embedder: Embedder


def default_deps() -> ServerDeps:
    # An MCP server is one long-running process with one event loop, so a
    # normal pooled engine is right here (unlike Celery tasks; see
    # apps/worker/runtime.py). pool_size is small: tool calls are short.
    engine = create_async_engine(
        get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5
    )
    return ServerDeps(
        sessions=async_sessionmaker(engine, expire_on_commit=False), embedder=get_embedder()
    )
