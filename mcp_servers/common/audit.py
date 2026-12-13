"""Write one audit_log row per MCP tool call.

Why a decorator and not the SDK's middleware: MCPServer.middleware is marked
provisional in SDK 2.x ("the signature may change in a minor release"), and
audit logging is a hard requirement. A decorator we own is stable, explicit
at every tool, and trivial to test.

Correlation: agents put `analysis_id` / `run_id` / `node` in the request's
`_meta` (MCP's standard per-request metadata), so tool signatures stay clean
and a human calling the same tool from Claude Desktop simply has no ids.
"""

import functools
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import Context
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.tracing import KIND, TOOL, extract, set_content, tracer
from db.models import AuditLog

log = logging.getLogger(__name__)

SUMMARY_CHARS = 500


def _summary(result: Any) -> str:
    """Short, human-readable digest of a tool result; the full result is not stored."""
    if isinstance(result, BaseModel):
        data = result.model_dump(mode="json")
        sizes = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        prefix = " ".join(f"{k}={n}" for k, n in sizes.items())
        text = json.dumps(data, ensure_ascii=False)
        return (f"[{prefix}] " if prefix else "") + text[:SUMMARY_CHARS]
    return str(result)[:SUMMARY_CHARS]


def _jsonable(kwargs: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in kwargs.items():
        if isinstance(v, Context):
            continue
        out[k] = v.model_dump(mode="json") if isinstance(v, BaseModel) else v
    # Round-trip through JSON so UUIDs, dates and Decimals become JSONB-safe strings.
    result: dict[str, Any] = json.loads(json.dumps(out, default=str))
    return result


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


class Auditor:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], server: str) -> None:
        self._sessions = sessions
        self._server = server

    def __call__[R](self, fn: Callable[..., Awaitable[R]]) -> Callable[..., Awaitable[R]]:
        tool = f"{self._server}.{fn.__name__}"

        # functools.wraps keeps the signature + annotations, which MCPServer
        # reads to build the tool's input/output JSON schema.
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> R:
            meta = _request_meta(kwargs)
            started = time.perf_counter()
            result: Any = None
            error: str | None = None
            # Continue the caller's trace (traceparent in _meta), if any.
            span = tracer.start_span(
                f"tool {tool}",
                context=extract(meta),
                kind=SpanKind.SERVER,
                attributes={KIND: TOOL, "tool.name": tool},
            )
            set_content(span, "input.value", _jsonable(kwargs))
            try:
                with trace.use_span(span, end_on_exit=True):
                    result = await fn(*args, **kwargs)
                    set_content(span, "output.value", _summary(result))
                return result  # type: ignore[no-any-return]
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                await self._write(
                    tool,
                    _jsonable(kwargs),
                    None if error else _summary(result),
                    int((time.perf_counter() - started) * 1000),
                    error,
                    meta,
                )

        return wrapper

    async def _write(
        self,
        tool: str,
        inputs: dict[str, Any],
        summary: str | None,
        latency_ms: int,
        error: str | None,
        meta: dict[str, Any],
    ) -> None:
        try:
            async with self._sessions() as session, session.begin():
                session.add(
                    AuditLog(
                        tool=tool,
                        input=inputs,
                        output_summary=summary,
                        latency_ms=latency_ms,
                        error=error,
                        analysis_id=_uuid_or_none(meta.get("analysis_id")),
                        run_id=str(meta["run_id"])[:128] if meta.get("run_id") else None,
                        node=str(meta["node"])[:128] if meta.get("node") else None,
                    )
                )
        except Exception:
            # The audit trail must never take a tool down with it; but make noise.
            log.exception("failed to write audit_log for %s", tool)


def _request_meta(kwargs: dict[str, Any]) -> dict[str, Any]:
    for v in kwargs.values():
        if isinstance(v, Context):
            try:
                return dict(v.request_context.meta or {})
            except ValueError:  # no active request (direct call in a unit test)
                return {}
    return {}
