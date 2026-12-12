"""Shared fixtures.

Unit tests (no marker) need nothing running. Tests marked `db` need the compose
Postgres (`make up`) and use a separate `tenderscout_test` database; they are
skipped, not failed, when it isn't reachable, so `make test` works anywhere.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from mcp.client.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ListToolsResult
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from core.config import get_settings
from core.embeddings import FakeEmbedder
from core.storage import InMemoryObjectStore
from ingestion.parsing.ocr import FakeOcr
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as create_company_server
from mcp_servers.tender_mcp.server import create_server as create_tender_server
from scripts.seed_demo import seed

FIXTURES = Path(__file__).parent / "fixtures"


def _test_db_url() -> str:
    if url := os.environ.get("TEST_DATABASE_URL"):
        return url
    # Default: same server/credentials as dev, different database.
    return (
        make_url(get_settings().database_url)
        .set(database="tenderscout_test")
        .render_as_string(hide_password=False)
    )


def alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()  # same as `alembic -x url=...`
    return cfg


async def _can_connect(url: str) -> bool:
    engine = create_async_engine(url)
    try:
        async with asyncio.timeout(2), engine.connect():
            return True
    except Exception:
        return False
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def migrated_db_url() -> Iterator[str]:
    """Apply all migrations to the test DB once per session.

    Sync fixture on purpose: Alembic's env.py calls asyncio.run(), which can't
    run inside pytest-asyncio's already-running loop.
    """
    url = _test_db_url()
    if not asyncio.run(_can_connect(url)):
        pytest.skip(f"Postgres not reachable at {make_url(url).host}; run `make up`")
    cfg = alembic_config(url)
    command.downgrade(cfg, "base")  # start clean even if a previous run crashed
    command.upgrade(cfg, "head")
    yield url


class _TaskGate:
    """An asyncio lock that the task holding it may re-enter (nested sessions)."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task[Any] | None = None
        self._depth = 0

    async def enter(self) -> None:
        task = asyncio.current_task()
        if self._owner is not None and self._owner is task:
            self._depth += 1
            return
        await self._lock.acquire()
        self._owner, self._depth = task, 1

    def exit(self) -> None:
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._lock.release()


def _serialized_session_class(gate: _TaskGate) -> type[AsyncSession]:
    class SerializedSession(AsyncSession):
        async def __aenter__(self) -> "SerializedSession":
            await gate.enter()
            try:
                await super().__aenter__()
            except BaseException:
                gate.exit()
                raise
            return self

        async def __aexit__(self, *exc: object) -> None:
            try:
                await super().__aexit__(*exc)
            finally:
                gate.exit()

    return SerializedSession


@pytest.fixture
async def sessions(migrated_db_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory whose work is rolled back after each test.

    Every session it makes is bound to one connection inside an outer
    transaction that is never committed. session.commit() / session.begin()
    in the code under test only use SAVEPOINTs, so tests stay isolated and the
    DB stays empty, even for code that opens several sessions (the pipeline).

    Concurrency: the agents run MCP calls in parallel, and in production each
    session gets its own pooled connection. Here they all share ONE
    connection, where two sessions' SAVEPOINTs would interleave ("savepoint
    does not exist"). So sessions take turns: each holds a gate for its
    lifetime (re-entrant per task, for nested sessions). Tests still exercise
    the concurrent code paths; only the DB access is serialised.
    """
    engine = create_async_engine(migrated_db_url)
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            yield async_sessionmaker(
                bind=conn,
                class_=_serialized_session_class(_TaskGate()),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            )
        finally:
            await trans.rollback()
    await engine.dispose()


@pytest.fixture
async def session(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """One session for the whole test, outside the gate (it lives for the whole
    test, so gating it would block every other session, e.g. MCP tool calls)."""
    plain = async_sessionmaker(
        bind=sessions.kw["bind"], join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    async with plain() as s:
        yield s


@pytest.fixture
def store() -> InMemoryObjectStore:
    return InMemoryObjectStore()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def fixture_pdf() -> Callable[[str], bytes]:
    def _load(name: str) -> bytes:
        return (FIXTURES / name).read_bytes()

    return _load


# --- MCP servers ------------------------------------------------------------------
# Tests talk to the servers through a real MCP client over an in-memory
# transport, so every call goes through protocol framing and input/output schema
# validation, exactly like Claude Desktop or an agent would. No subprocess, no port.


@pytest.fixture
async def demo(
    sessions: async_sessionmaker[AsyncSession],
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
) -> dict[str, uuid.UUID]:
    """The `make seed` demo data, ingested with fake embedder + fake OCR."""
    ocr = FakeOcr("SPECIAL CONDITIONS. Three year onsite warranty. Payment within 30 days.")
    return await seed(sessions, store, embedder, ocr)


@pytest.fixture
def mcp_deps(sessions: async_sessionmaker[AsyncSession], embedder: FakeEmbedder) -> ServerDeps:
    return ServerDeps(sessions=sessions, embedder=embedder)


class McpTestClient:
    """A real MCP client that opens a fresh in-memory session per call.

    Why not one long-lived `async with Client(...)` in a fixture: the client
    runs an anyio task group, and pytest-asyncio sets up and tears down
    fixtures in different tasks, which anyio rejects. Connecting in memory
    costs ~1 ms, so per-call sessions are simplest and fully isolated.
    """

    def __init__(self, server: MCPServer) -> None:
        self._server = server

    async def call_tool(
        self, name: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None
    ) -> CallToolResult:
        async with Client(self._server) as client:
            return await client.call_tool(name, arguments, meta=meta)  # type: ignore[arg-type]

    async def list_tools(self) -> ListToolsResult:
        async with Client(self._server) as client:
            return await client.list_tools()


@pytest.fixture
def tender_client(mcp_deps: ServerDeps) -> McpTestClient:
    return McpTestClient(create_tender_server(mcp_deps))


@pytest.fixture
def company_client(mcp_deps: ServerDeps) -> McpTestClient:
    return McpTestClient(create_company_server(mcp_deps))


async def call_ok(
    client: McpTestClient, tool: str, args: dict[str, Any], meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call a tool, assert it succeeded, return its structured (schema-checked) output."""
    result = await client.call_tool(tool, args, meta=meta)
    assert not result.is_error, result.content
    structured: dict[str, Any] | None = result.structured_content
    assert structured is not None
    return structured


async def call_error(client: McpTestClient, tool: str, args: dict[str, Any]) -> str:
    """Call a tool, assert it failed as a *tool error*, return the message."""
    result = await client.call_tool(tool, args)
    assert result.is_error
    return " ".join(getattr(c, "text", "") for c in result.content)
