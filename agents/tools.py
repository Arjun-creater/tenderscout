"""The agents' only way to read or write data: our two MCP servers.

Agents never import SQLAlchemy models or open DB sessions for tender/company
data (CLAUDE.md: "agents never touch the DB directly"). They call MCP tools,
which gives one audited, schema-validated boundary that Claude Desktop, the
Inspector and these agents all share.

Why not langchain-mcp-adapters: that library turns MCP tools into LangChain
tools for an LLM to *choose* to call. Our nodes call tools in fixed code
(the LLM never picks tools in this graph), so a thin typed client is
simpler, cheaper, and deterministic to test.

Every call carries `_meta` = {analysis_id, run_id, node}; the servers' audit
decorator copies it into audit_log, so each row says which node called what.
"""

import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from mcp.client.client import Client
from mcp.server.mcpserver import MCPServer
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel

from core.tracing import KIND, TOOL, inject, set_content, tracer
from db.models.enums import ChunkKind, CompanyDocType, TenderDocKind
from mcp_servers.company_mcp.schemas import (
    CompanyDocumentsResult,
    CompanyProfile,
    FlagResult,
    MatchHistory,
    PastProjectsResult,
)
from mcp_servers.tender_mcp.schemas import ScreenResult, TenderChunksResult, TenderDetail

McpTarget = MCPServer | str  # an in-process server (tests) or a Streamable HTTP URL


class ToolCallError(Exception):
    """An MCP tool reported an error (e.g. unknown tender id)."""

    def __init__(self, tool: str, message: str) -> None:
        super().__init__(f"{tool}: {message}")
        self.tool = tool


def _jsonable(args: dict[str, Any]) -> dict[str, Any]:
    # UUID/date/Decimal -> strings; the server's Pydantic validation parses them back.
    clean = {k: v for k, v in args.items() if v is not None}
    result: dict[str, Any] = json.loads(json.dumps(clean, default=str))
    return result


class McpTools:
    """Typed wrappers over the MCP tools, bound to one analysis run.

    A new MCP session is opened per call. Locally that costs a few ms (HTTP
    keep-alive, tiny initialize handshake) against tool calls of 10-100 ms,
    and it sidesteps sharing one session's task group across LangGraph's
    parallel branches. If it ever shows up in latency, pool sessions here.
    """

    def __init__(
        self,
        tender: McpTarget,
        company: McpTarget,
        *,
        analysis_id: uuid.UUID | None = None,
        run_id: str | None = None,
    ) -> None:
        self._targets = {"tender": tender, "company": company}
        self._meta_base = {
            "analysis_id": str(analysis_id) if analysis_id else None,
            "run_id": run_id,
        }

    async def _call[M: BaseModel](
        self, server: str, tool: str, args: dict[str, Any], node: str, out: type[M]
    ) -> M:
        meta = {k: v for k, v in {**self._meta_base, "node": node}.items() if v}
        with tracer.start_as_current_span(
            f"mcp {server}.{tool}",
            kind=SpanKind.CLIENT,
            attributes={KIND: TOOL, "tool.name": tool, "mcp.server": server},
        ) as span:
            set_content(span, "input.value", _jsonable(args))
            inject(meta)  # traceparent: the server's span joins this trace
            async with Client(self._targets[server]) as client:
                result = await client.call_tool(tool, _jsonable(args), meta=meta)  # type: ignore[arg-type]
            if result.is_error:
                span.set_status(Status(StatusCode.ERROR, "tool returned an error"))
        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content)
            raise ToolCallError(tool, text or "unknown error")
        if result.structured_content is None:
            raise ToolCallError(tool, "no structured content in the response")
        return out.model_validate(result.structured_content)

    # --- tender-mcp -----------------------------------------------------------

    async def get_tender(self, tender_id: uuid.UUID, *, node: str) -> TenderDetail:
        return await self._call(
            "tender", "get_tender", {"tender_id": tender_id}, node, TenderDetail
        )

    async def get_tender_chunks(
        self,
        tender_id: uuid.UUID,
        *,
        node: str,
        query: str | None = None,
        pages: list[int] | None = None,
        top_k: int = 8,
        kinds: list[ChunkKind] | None = None,
        document_kinds: list[TenderDocKind] | None = None,
    ) -> TenderChunksResult:
        args = {
            "tender_id": tender_id,
            "query": query,
            "pages": pages,
            "top_k": top_k,
            "kinds": kinds,
            "document_kinds": document_kinds,
        }
        return await self._call("tender", "get_tender_chunks", args, node, TenderChunksResult)

    async def screen_tenders(
        self,
        profile_text: str,
        *,
        node: str,
        states: list[str] | None = None,
        max_value: Decimal | int | None = None,
        min_value: Decimal | int | None = None,
        min_days_to_deadline: int = 3,
        exclude_tender_ids: list[uuid.UUID] | None = None,
        min_similarity: float = 0.0,
        top_k: int = 20,
    ) -> ScreenResult:
        args = {
            "profile_text": profile_text,
            "states": states or [],
            "max_value": max_value,
            "min_value": min_value,
            "min_days_to_deadline": min_days_to_deadline,
            "exclude_tender_ids": exclude_tender_ids or [],
            "min_similarity": min_similarity,
            "top_k": top_k,
        }
        return await self._call("tender", "screen_tenders", args, node, ScreenResult)

    # --- company-mcp ----------------------------------------------------------

    async def get_profile(self, company_id: uuid.UUID, *, node: str) -> CompanyProfile:
        return await self._call(
            "company", "get_profile", {"company_id": company_id}, node, CompanyProfile
        )

    async def list_documents(
        self, company_id: uuid.UUID, *, node: str, valid_on: date | None = None
    ) -> CompanyDocumentsResult:
        args = {"company_id": company_id, "valid_on": valid_on}
        return await self._call("company", "list_documents", args, node, CompanyDocumentsResult)

    async def get_past_projects(
        self,
        company_id: uuid.UUID,
        *,
        node: str,
        government_only: bool = False,
        min_value: Decimal | int | None = None,
        completed_after: date | None = None,
        limit: int = 50,
    ) -> PastProjectsResult:
        args = {
            "company_id": company_id,
            "government_only": government_only,
            "min_value": min_value,
            "completed_after": completed_after,
            "limit": limit,
        }
        return await self._call("company", "get_past_projects", args, node, PastProjectsResult)

    async def get_match_history(self, company_id: uuid.UUID, *, node: str) -> MatchHistory:
        return await self._call(
            "company", "get_match_history", {"company_id": company_id}, node, MatchHistory
        )

    async def flag_missing_document(
        self,
        company_id: uuid.UUID,
        doc_type: CompanyDocType,
        reason: str,
        *,
        node: str,
        tender_id: uuid.UUID | None = None,
        analysis_id: uuid.UUID | None = None,
    ) -> FlagResult:
        args = {
            "company_id": company_id,
            "doc_type": doc_type,
            "reason": reason[:1000],
            "tender_id": tender_id,
            "analysis_id": analysis_id,
        }
        return await self._call("company", "flag_missing_document", args, node, FlagResult)
