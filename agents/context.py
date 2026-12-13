"""Runtime context: the clients a node needs, passed alongside the state.

LangGraph concept, runtime context: `StateGraph(BidState, context_schema=
BidContext)` lets every node declare a `runtime: Runtime[BidContext]`
parameter and receive this object. Unlike state it is not checkpointed or
merged, so it can hold live clients. That keeps nodes pure functions of
(state, context), and tests swap in FakeLLM + in-memory MCP servers just by
passing a different context.
"""

import json
import logging
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from opentelemetry.trace import Span
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.tools import McpTools
from core.llm import LLMClient, LLMError, LLMResult, PromptSpec, Usage
from core.tracing import KIND, LLM, set_content, tracer
from db.models import AuditLog

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BidContext:
    llm: LLMClient
    tools: McpTools
    # Used ONLY to write audit_log rows for LLM calls (MCP calls are audited by
    # the servers). Tender and company data still come exclusively via MCP.
    audit_sessions: async_sessionmaker[AsyncSession]
    analysis_id: uuid.UUID | None = None
    run_id: str | None = None
    extract_context_tokens: int = 12000

    async def ask[T: BaseModel](
        self, node: str, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        """Call the LLM: one span (a child of the node's) and one audit_log row."""
        started = time.perf_counter()
        with tracer.start_as_current_span(
            f"llm {prompt.ref}",
            attributes={
                KIND: LLM,
                "llm.model_name": self.llm.model_name,
                "gen_ai.request.model": self.llm.model_name,
                "llm.prompt_template.version": prompt.ref,
                "langgraph.node": node,
            },
        ) as span:
            set_content(span, "input.value", dict(variables))
            try:
                result = await self.llm.structured(prompt, variables, schema)
            except LLMError as exc:
                await self._audit(node, prompt, variables, None, None, started, str(exc))
                raise  # the span records the exception and an error status
            _record_usage(span, result.usage)
            set_content(span, "output.value", result.output.model_dump_json())
        await self._audit(node, prompt, variables, result.usage, result.output, started, None)
        return result

    async def _audit(
        self,
        node: str,
        prompt: PromptSpec,
        variables: Mapping[str, str],
        usage: Usage | None,
        output: BaseModel | None,
        started: float,
        error: str | None,
    ) -> None:
        # Input: sizes, not text. The tender text is in MinIO already and the
        # prompt text is versioned in git; storing both again per call would
        # bloat audit_log without adding information.
        inputs = {
            "prompt": prompt.ref,
            "effort": prompt.effort,
            "variable_chars": {k: len(v) for k, v in variables.items()},
        }
        latency = usage.latency_ms if usage and usage.latency_ms else None
        try:
            async with self.audit_sessions() as session, session.begin():
                session.add(
                    AuditLog(
                        analysis_id=self.analysis_id,
                        run_id=self.run_id,
                        node=node,
                        tool=f"llm.{prompt.ref}"[:128],
                        input=inputs,
                        output_summary=output.model_dump_json()[:500] if output else None,
                        latency_ms=latency or int((time.perf_counter() - started) * 1000),
                        model_name=usage.model if usage else self.llm.model_name,
                        tokens_in=usage.input_tokens if usage else None,
                        tokens_out=usage.output_tokens if usage else None,
                        cost_usd=usage.cost_usd if usage else None,
                        error=error,
                    )
                )
        except Exception:
            log.exception("failed to write audit_log for %s", prompt.ref)


def _record_usage(span: Span, usage: Usage) -> None:
    span.set_attributes(
        {
            "llm.model_name": usage.model,  # the model that answered (maybe a fallback)
            "gen_ai.response.model": usage.model,
            "llm.token_count.prompt": usage.input_tokens,
            "llm.token_count.completion": usage.output_tokens,
            "llm.token_count.total": usage.input_tokens + usage.output_tokens,
            "gen_ai.usage.input_tokens": usage.input_tokens,
            "gen_ai.usage.output_tokens": usage.output_tokens,
            "llm.fallback_used": usage.fallback_used,
        }
    )
    if usage.cost_usd is not None:
        span.set_attribute("llm.cost_usd", float(usage.cost_usd))


def dumps_compact(data: object) -> str:
    """JSON for prompts: compact, non-ASCII kept (Hindi stays readable)."""
    return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))


@dataclass(frozen=True)
class MatchContext(BidContext):
    """BidContext's clients plus the matching funnel's knobs (from Settings)."""

    top_k: int = 20  # only this many tenders ever reach the LLM per run
    min_similarity: float = 0.35
    min_days_to_deadline: int = 3  # less than this is too little time to prepare a bid
    max_value_multiple: int = 5  # tender value <= this x the company's average turnover
