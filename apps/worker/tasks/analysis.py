"""Run or resume a bid analysis in the worker.

Why the worker and not the API process: a run takes a minute or more of LLM
and MCP calls, must survive an API restart or deploy, and its resume can
come days later. The API only writes the request down and enqueues it; the
worker runs the graph, checkpoints to Postgres and publishes progress to a
Redis Stream that the API's SSE endpoint reads.

No automatic retries: a run makes paid LLM calls, and most failures (bad
tender, refusal) would fail the same way again. A redelivered task (worker
died mid-run, acks_late) is still safe: advance() continues from the last
checkpoint and skips input that was already applied.
"""

import asyncio
import logging
import uuid
from typing import Any

from agents.checkpoint import postgres_checkpointer
from agents.runner import AgentDeps, advance
from agents.state import HumanInput
from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import checkpoint_db_url, get_settings
from core.events import redis_event_bus
from core.llm import get_llm

log = logging.getLogger(__name__)


async def _advance(analysis_id: uuid.UUID, human: HumanInput | None) -> str:
    settings = get_settings()
    events = redis_event_bus(settings.redis_url, settings.events_ttl_s)
    try:
        async with (
            task_sessions() as sessions,
            postgres_checkpointer(checkpoint_db_url(settings), settings.checkpoint_schema) as saver,
        ):
            deps = AgentDeps(
                llm=get_llm(),
                sessions=sessions,
                tender_mcp=settings.tender_mcp_url,
                company_mcp=settings.company_mcp_url,
                checkpointer=saver,
                events=events,
                extract_context_tokens=settings.extract_context_tokens,
            )
            outcome = await advance(analysis_id, deps, human)
    finally:
        await events.aclose()
    return outcome.status.value


# A hard ceiling so a hung provider call can't hold a worker forever.
@celery_app.task(name="advance_analysis", time_limit=1800)
def advance_analysis_task(analysis_id: str, human: dict[str, Any] | None = None) -> str:
    parsed = HumanInput.model_validate(human) if human is not None else None
    return asyncio.run(_advance(uuid.UUID(analysis_id), parsed))
