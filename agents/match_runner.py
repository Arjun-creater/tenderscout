"""Run the matching graph for one company and record it.

The `match_runs` row is created first (status running), so audit rows of the
run can carry its id as run_id, and a crash leaves a 'failed' row. After the
graph, matches are upserted (one row per company x tender) and the run row
gets the funnel counts, tokens, cost and the no-filter baseline.
"""

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.context import MatchContext
from agents.match_cost import estimate_run_cost
from agents.matching_graph import build_matching_graph
from agents.prompts import MATCH_PROMPT_SET
from agents.state import MatchState, ScoredMatch
from agents.tools import McpTarget, McpTools
from core.config import Settings
from core.llm import LLMClient
from core.tracing import AGENT, KIND, tracer
from db.models import Match, MatchRun

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MatchSettings:
    top_k: int = 20
    min_similarity: float = 0.35
    min_days_to_deadline: int = 3
    max_value_multiple: int = 5
    notify_min_score: int = 60
    reference_model: str = "claude-opus-5-5"

    @classmethod
    def from_settings(cls, s: Settings) -> "MatchSettings":
        return cls(
            top_k=s.match_top_k,
            min_similarity=s.match_min_similarity,
            min_days_to_deadline=s.match_min_days_to_deadline,
            max_value_multiple=s.match_max_value_multiple,
            notify_min_score=s.digest_min_score,
            reference_model=s.match_reference_model,
        )


@dataclass(frozen=True)
class MatchOutcome:
    run: MatchRun
    scored: list[ScoredMatch] = field(default_factory=list)


async def run_matching(
    company_id: uuid.UUID,
    *,
    llm: LLMClient,
    sessions: async_sessionmaker[AsyncSession],
    tender_mcp: McpTarget,
    company_mcp: McpTarget,
    settings: MatchSettings | None = None,
) -> MatchOutcome:
    with tracer.start_as_current_span(
        "matching run",
        attributes={KIND: AGENT, "company.id": str(company_id), "llm.model_name": llm.model_name},
    ):
        return await _run_matching(
            company_id,
            llm=llm,
            sessions=sessions,
            tender_mcp=tender_mcp,
            company_mcp=company_mcp,
            settings=settings,
        )


async def _run_matching(
    company_id: uuid.UUID,
    *,
    llm: LLMClient,
    sessions: async_sessionmaker[AsyncSession],
    tender_mcp: McpTarget,
    company_mcp: McpTarget,
    settings: MatchSettings | None,
) -> MatchOutcome:
    cfg = settings or MatchSettings()
    started = time.perf_counter()
    async with sessions() as session, session.begin():
        run = MatchRun(
            id=uuid.uuid4(),
            company_id=company_id,
            status="running",
            model_name=llm.model_name,
            prompt_version=MATCH_PROMPT_SET,
            reference_model=cfg.reference_model,
        )
        session.add(run)
    run_id = str(run.id)

    context = MatchContext(
        llm=llm,
        tools=McpTools(tender_mcp, company_mcp, run_id=run_id),
        audit_sessions=sessions,
        run_id=run_id,
        top_k=cfg.top_k,
        min_similarity=cfg.min_similarity,
        min_days_to_deadline=cfg.min_days_to_deadline,
        max_value_multiple=cfg.max_value_multiple,
    )
    try:
        final = cast(
            MatchState,
            await build_matching_graph().ainvoke(
                {"run_id": run_id, "company_id": company_id}, context=context
            ),
        )
    except Exception as exc:
        log.exception("matching run %s failed", run_id)
        await _update(
            sessions,
            run.id,
            status="failed",
            error=f"{type(exc).__name__}: {exc}"[:2000],
            finished_at=datetime.now(UTC),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        raise

    scored = final.get("scored", [])
    await _save_matches(sessions, company_id, run.id, llm.model_name, scored)
    values = _run_values(final, cfg)
    values |= {
        "finished_at": datetime.now(UTC),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }
    row = await _update(sessions, run.id, **values)
    return MatchOutcome(run=row, scored=scored)


def _run_values(final: MatchState, cfg: MatchSettings) -> dict[str, Any]:
    screen = final["screen"]
    usage = final.get("llm_usage", [])
    errors = final.get("errors", [])
    scored = final.get("scored", [])
    chars = final.get("prompt_chars", {"fixed": 0, "cards": 0})
    tokens_in = sum(u.input_tokens + u.cache_read_tokens + u.cache_write_tokens for u in usage)
    tokens_out = sum(u.output_tokens for u in usage)
    costs = [u.cost_usd for u in usage]
    # Reranked = tenders whose card the LLM actually read (0 if the call failed).
    reranked = len(scored) if usage else 0
    est = estimate_run_cost(
        open_tenders=screen.open_tenders,
        reranked=reranked,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        fixed_chars=chars["fixed"],
        card_chars=chars["cards"],
        batch_size=cfg.top_k,
        reference_model=cfg.reference_model,
    )
    return {
        "status": "partial" if errors else "completed",
        "error": "; ".join(errors)[:2000] or None,
        "open_tenders": screen.open_tenders,
        "after_filters": screen.after_filters,
        "after_embedding": screen.after_embedding,
        "reranked": reranked,
        "matched": sum(1 for s in scored if (s.llm_score or 0) >= cfg.notify_min_score),
        "llm_calls": len(usage),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        # None if any call's cost is unknown (a model missing from the price table).
        "cost_usd": None
        if any(c is None for c in costs)
        else sum((c for c in costs if c is not None), Decimal(0)),
        "baseline_tokens_in": est.baseline_tokens_in,
        "baseline_tokens_out": est.baseline_tokens_out,
        "reference_cost_usd": est.reference_cost_usd,
        "baseline_reference_cost_usd": est.baseline_reference_cost_usd,
    }


async def _save_matches(
    sessions: async_sessionmaker[AsyncSession],
    company_id: uuid.UUID,
    run_id: uuid.UUID,
    model_name: str,
    scored: list[ScoredMatch],
) -> None:
    if not scored:
        return
    rows = [
        {
            "id": uuid.uuid4(),
            "company_id": company_id,
            "tender_id": s.tender_id,
            "embedding_score": s.embedding_score,
            "llm_score": s.llm_score,
            "llm_reason": s.reason,
            "concerns": s.concerns,
            "model_name": model_name,
            "prompt_version": MATCH_PROMPT_SET,
            "match_run_id": run_id,
        }
        for s in scored
    ]
    stmt = insert(Match).values(rows)
    # Upsert: a tender seen before but left unranked (failed call) gets its
    # score now. notified_at is untouched, so nobody is notified twice.
    stmt = stmt.on_conflict_do_update(
        index_elements=["company_id", "tender_id"],
        set_={
            k: stmt.excluded[k]
            for k in (
                "embedding_score",
                "llm_score",
                "llm_reason",
                "concerns",
                "model_name",
                "prompt_version",
                "match_run_id",
            )
        },
    )
    async with sessions() as session, session.begin():
        await session.execute(stmt)


async def _update(
    sessions: async_sessionmaker[AsyncSession], run_id: uuid.UUID, **values: Any
) -> MatchRun:
    async with sessions() as session, session.begin():
        row = await session.get(MatchRun, run_id)
        assert row is not None
        for key, value in values.items():
            setattr(row, key, value)
    return row
