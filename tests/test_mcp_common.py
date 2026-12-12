"""Cross-cutting MCP behaviour: tool schemas/annotations and audit logging."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import AuditLog
from mcp_servers.common.audit import Auditor
from tests.conftest import McpTestClient, call_error, call_ok

pytestmark = pytest.mark.db

TENDER_TOOLS = {
    "search_tenders",
    "get_tender",
    "get_tender_chunks",
    "get_corrigenda",
    "screen_tenders",
}
COMPANY_TOOLS = {
    "get_profile",
    "list_documents",
    "get_past_projects",
    "flag_missing_document",
    "get_match_history",
}


async def test_tender_tools_are_typed_documented_and_read_only(
    tender_client: McpTestClient,
) -> None:
    tools = {t.name: t for t in (await tender_client.list_tools()).tools}
    assert set(tools) == TENDER_TOOLS
    for tool in tools.values():
        assert tool.description and len(tool.description) > 40
        assert tool.output_schema is not None
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        assert "ctx" not in tool.input_schema["properties"]  # Context is injected, not an input
    chunk_props = tools["get_tender_chunks"].input_schema["properties"]
    assert chunk_props["top_k"]["maximum"] == 20  # the limit is in the schema the LLM sees


async def test_company_tools_mark_the_one_write_tool(company_client: McpTestClient) -> None:
    tools = {t.name: t for t in (await company_client.list_tools()).tools}
    assert set(tools) == COMPANY_TOOLS
    flag = tools["flag_missing_document"].annotations
    assert flag is not None
    assert (flag.read_only_hint, flag.destructive_hint, flag.idempotent_hint) == (
        False,
        False,
        True,
    )
    for name in COMPANY_TOOLS - {"flag_missing_document"}:
        assert tools[name].annotations.read_only_hint is True  # type: ignore[union-attr]


async def _audit_rows(sessions: async_sessionmaker[AsyncSession]) -> list[AuditLog]:
    async with sessions() as s:
        return list(await s.scalars(select(AuditLog).order_by(AuditLog.id)))


async def test_every_call_is_audited_with_meta_correlation(
    tender_client: McpTestClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = "run-123"
    await call_ok(
        tender_client,
        "get_tender_chunks",
        {"tender_id": str(demo["DEMO-DESKTOPS-2026"]), "query": "EMD", "top_k": 2},
        meta={"run_id": run_id, "node": "financial_checker", "analysis_id": "not-a-uuid"},
    )
    [row] = [r for r in await _audit_rows(sessions) if r.run_id == run_id]
    assert row.tool == "tender-mcp.get_tender_chunks"
    assert row.node == "financial_checker"
    assert row.analysis_id is None  # invalid UUID in meta is ignored, not a crash
    assert row.input == {
        "tender_id": str(demo["DEMO-DESKTOPS-2026"]),
        "query": "EMD",
        "pages": None,
        "top_k": 2,
        "kinds": None,
        "document_kinds": None,
    }
    assert row.output_summary and row.output_summary.startswith("[chunks=2]")
    assert row.latency_ms is not None and row.error is None


async def test_failed_calls_are_audited_with_the_error(
    tender_client: McpTestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await call_error(tender_client, "get_tender", {"tender_id": str(uuid.uuid4())})
    [row] = await _audit_rows(sessions)
    assert row.tool == "tender-mcp.get_tender"
    assert row.error and "No tender with id" in row.error
    assert row.output_summary is None


async def test_audit_failure_never_breaks_the_tool(caplog: pytest.LogCaptureFixture) -> None:
    def broken_sessions() -> object:
        raise RuntimeError("audit DB down")

    auditor = Auditor(broken_sessions, "test-mcp")  # type: ignore[arg-type]

    @auditor
    async def some_tool(x: int) -> int:
        return x * 2

    assert await some_tool(x=21) == 42  # the tool's answer still comes back
    assert "failed to write audit_log for test-mcp.some_tool" in caplog.text
