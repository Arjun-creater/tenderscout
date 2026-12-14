"""Drive a bid analysis through the graph and record it in `analyses`.

The graph does the analysis; this module records it and publishes progress.
One entry point, `advance()`, covers every way a run moves forward:

- a new analysis: start from load_tender;
- a person's input (decision or question): resume the paused graph with
  `Command(resume=...)`;
- a worker that crashed mid-run: continue from the last checkpoint
  (graph input None means "carry on from the saved state").

It looks at the saved checkpoint to tell these apart, which also makes it
idempotent: Celery redelivers a task whose worker died (acks_late), and a
redelivered question or decision that was already applied is skipped, not
answered twice.

Persisting here (not in a graph node) keeps the nodes free of SQL. The row
is created *before* the graph runs, so audit rows and flags written during
the run can reference it, and a crash leaves a 'failed' row, not nothing.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command, StateSnapshot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.bid_graph import BidGraph, build_bid_graph
from agents.context import BidContext
from agents.nodes.load import AnalysisError
from agents.prompts import PROMPT_SET
from agents.state import Assessment, BidState, Decision, HumanInput
from agents.tools import McpTarget, McpTools
from core.events import EventBus, NullEventBus
from core.llm import LLMClient, LLMRateLimitError, LLMUnavailableError
from core.tracing import AGENT, KIND, tracer
from db.models import Analysis
from db.models.enums import AnalysisStatus

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentDeps:
    """Everything a run needs besides its id. Built per worker task."""

    llm: LLMClient
    sessions: async_sessionmaker[AsyncSession]
    tender_mcp: McpTarget
    company_mcp: McpTarget
    checkpointer: BaseCheckpointSaver  # type: ignore[type-arg]
    events: EventBus = field(default_factory=NullEventBus)
    extract_context_tokens: int = 12000


@dataclass(frozen=True)
class AnalysisOutcome:
    analysis_id: uuid.UUID
    run_id: str
    status: AnalysisStatus
    state: BidState

    @property
    def assessment(self) -> Assessment:
        return self.state["assessment"]


class NotAwaitingInputError(Exception):
    """Human input arrived for a run that isn't paused at the decision point."""


async def create_analysis(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: uuid.UUID,
    tender_id: uuid.UUID,
    model_name: str,
) -> Analysis:
    async with sessions() as session, session.begin():
        analysis = Analysis(
            id=uuid.uuid4(),
            company_id=company_id,
            tender_id=tender_id,
            status=AnalysisStatus.PENDING,
            thread_id=str(uuid.uuid4()),  # the LangGraph checkpoint thread (and run id)
            model_name=model_name,
            prompt_version=PROMPT_SET,
        )
        session.add(analysis)
    return analysis


GraphInput = BidState | Command[Any] | None


class _Skip:
    """Nothing to run: finished, waiting for a person, or input already applied."""


_SKIP = _Skip()


def _already_applied(values: dict[str, Any], human: HumanInput) -> bool:
    if human.action == "question":
        return any(q.question_id == human.question_id for q in values.get("qa", []))
    return "decision" in values


def _graph_input(
    snap: StateSnapshot, human: HumanInput | None, initial: BidState
) -> GraphInput | _Skip:
    if not snap.values:
        if human is not None:
            raise NotAwaitingInputError("the analysis has not run yet")
        return initial
    paused = bool(snap.interrupts)
    if human is not None and not _already_applied(snap.values, human):
        if not paused:
            raise NotAwaitingInputError("the analysis is not waiting for a decision")
        return Command(resume=human.model_dump(mode="json"))
    if snap.next and not paused:
        return None  # a crashed run: continue from the last checkpoint
    return _SKIP  # finished, waiting for a person, or this input was already applied


def summarize(update: dict[str, Any] | None) -> dict[str, Any]:
    """Short, text-free progress data for SSE: counts and the headline numbers."""
    out: dict[str, Any] = {}
    for key, value in (update or {}).items():
        if isinstance(value, list):
            out[key] = len(value)
        elif isinstance(value, Assessment):
            out.update(recommendation=value.recommendation, score=value.score)
        elif isinstance(value, Decision):
            out["decision"] = value.decision
    return out


async def advance(
    analysis_id: uuid.UUID, deps: AgentDeps, human: HumanInput | None = None
) -> AnalysisOutcome:
    """Run the graph from where it is: a new run, or resumed with a person's input."""
    # The root span of one trace per step (start, each question, the decision).
    # session.id groups all the steps of one analysis together in Phoenix.
    with tracer.start_as_current_span(
        "bid analysis",
        attributes={
            KIND: AGENT,
            "session.id": str(analysis_id),
            "analysis.id": str(analysis_id),
            "analysis.step": human.action if human else "start",
            "llm.model_name": deps.llm.model_name,
        },
    ) as span:
        outcome = await _advance(analysis_id, deps, human)
        span.set_attribute("analysis.status", str(outcome.status))
        if "assessment" in outcome.state:
            span.set_attribute("analysis.recommendation", str(outcome.assessment.recommendation))
        return outcome


async def _advance(
    analysis_id: uuid.UUID, deps: AgentDeps, human: HumanInput | None
) -> AnalysisOutcome:
    async with deps.sessions() as session:
        row = await session.get(Analysis, analysis_id)
        if row is None:
            raise LookupError(f"analysis {analysis_id} not found")
        thread_id = row.thread_id or str(analysis_id)
        # Plain uuid.UUID: asyncpg returns its own UUID subclass, which the
        # strict checkpoint serializer (agents/checkpoint.py) refuses to load
        # back, so a resumed run would lose its ids.
        initial: BidState = {
            "analysis_id": uuid.UUID(str(analysis_id)),
            "run_id": thread_id,
            "company_id": uuid.UUID(str(row.company_id)),
            "tender_id": uuid.UUID(str(row.tender_id)),
        }

    graph = build_bid_graph(deps.checkpointer)
    config: Any = {"configurable": {"thread_id": thread_id}}
    graph_input = _graph_input(await graph.aget_state(config), human, initial)
    if isinstance(graph_input, _Skip):
        return await _outcome(graph, config, analysis_id, thread_id)

    await save_analysis(deps.sessions, analysis_id, status=AnalysisStatus.RUNNING, error=None)
    await deps.events.publish(analysis_id, "status", {"status": AnalysisStatus.RUNNING})
    context = BidContext(
        llm=deps.llm,
        tools=McpTools(
            deps.tender_mcp, deps.company_mcp, analysis_id=analysis_id, run_id=thread_id
        ),
        audit_sessions=deps.sessions,
        analysis_id=analysis_id,
        run_id=thread_id,
        extract_context_tokens=deps.extract_context_tokens,
    )
    try:
        await _stream(graph, graph_input, config, context, deps.events, analysis_id)
    except Exception as exc:
        log.exception("bid analysis %s failed", analysis_id)
        error = user_error(exc)
        await save_analysis(deps.sessions, analysis_id, status=AnalysisStatus.FAILED, error=error)
        await deps.events.publish(analysis_id, "failed", {"error": error})
        raise

    outcome = await _outcome(graph, config, analysis_id, thread_id)
    await _persist(deps.sessions, outcome)
    event = (
        "awaiting_decision" if outcome.status is AnalysisStatus.AWAITING_DECISION else "completed"
    )
    await deps.events.publish(analysis_id, event, {"status": outcome.status})
    return outcome


SUPPORT_EMAIL = "support@tenderscout.in"


def user_error(exc: Exception) -> str:
    """What a failed run tells the user.

    The raw exception (class, provider message, sometimes a request URL) goes
    to the log only: it means nothing to a business owner and can leak
    internals. The user gets what happened and what to do next.
    """
    if isinstance(exc, AnalysisError):
        return str(exc)  # written for the user ("upload the tender PDF ...")
    if isinstance(exc, LLMRateLimitError):
        return (
            "The AI models have reached their usage limit for now. "
            "Please run the analysis again in an hour."
        )
    if isinstance(exc, LLMUnavailableError):
        return (
            "The AI models are unavailable right now. "
            "Please run the analysis again in a few minutes."
        )
    return (
        "Something went wrong while analysing this tender. Please run it again; "
        f"if it fails again, write to {SUPPORT_EMAIL}."
    )


async def _stream(
    graph: BidGraph,
    graph_input: GraphInput,
    config: Any,
    context: BidContext,
    events: EventBus,
    analysis_id: uuid.UUID,
) -> None:
    # stream_mode="updates": one item per finished node, {node_name: its update}.
    async for chunk in graph.astream(graph_input, config, context=context, stream_mode="updates"):
        for node, update in chunk.items():
            if node == "__interrupt__":
                continue  # reported once the run settles, as awaiting_decision
            await events.publish(analysis_id, "node", {"node": node, **summarize(update)})
            if node == "qa_node" and update:
                for item in update.get("qa", []):
                    await events.publish(analysis_id, "qa_answer", item.model_dump(mode="json"))


async def _outcome(
    graph: BidGraph, config: Any, analysis_id: uuid.UUID, thread_id: str
) -> AnalysisOutcome:
    snap = await graph.aget_state(config)
    if snap.interrupts:
        status = AnalysisStatus.AWAITING_DECISION
    elif snap.next:
        status = AnalysisStatus.RUNNING
    else:
        status = AnalysisStatus.COMPLETED
    state: BidState = snap.values  # type: ignore[assignment]
    return AnalysisOutcome(analysis_id=analysis_id, run_id=thread_id, status=status, state=state)


def _dump(items: list[Any]) -> list[dict[str, Any]]:
    return [i.model_dump(mode="json") for i in items]


async def _persist(sessions: async_sessionmaker[AsyncSession], out: AnalysisOutcome) -> None:
    s = out.state
    values: dict[str, Any] = {
        "status": out.status,
        "requirements": _dump(s.get("requirements", [])),
        "check_results": _dump(s.get("results", [])),
        "risks": _dump(s.get("risks", [])),
        "qa": _dump(s.get("qa", [])),
        "checklist": _dump(s.get("checklist", [])),
        "drafts": _dump(s.get("drafts", [])),
    }
    if a := s.get("assessment"):
        values |= {
            "recommendation": a.recommendation,
            "score": a.score,
            "reasons": a.reasons,
            "missing_documents": _dump(a.missing_documents),
            "summary": a.summary,
        }
    if d := s.get("decision"):
        values |= {"decision": d.decision, "decided_by": d.by, "decision_note": d.note}
    await save_analysis(sessions, out.analysis_id, **values)


async def save_analysis(
    sessions: async_sessionmaker[AsyncSession], analysis_id: uuid.UUID, **values: Any
) -> None:
    async with sessions() as session, session.begin():
        row = await session.get(Analysis, analysis_id)
        assert row is not None
        for key, value in values.items():
            setattr(row, key, value)
        if values.get("decision") is not None and row.decided_at is None:
            row.decided_at = datetime.now(UTC)


async def run_bid_analysis(
    *,
    company_id: uuid.UUID,
    tender_id: uuid.UUID,
    llm: LLMClient,
    sessions: async_sessionmaker[AsyncSession],
    tender_mcp: McpTarget,
    company_mcp: McpTarget,
    checkpointer: BaseCheckpointSaver,  # type: ignore[type-arg]
    events: EventBus | None = None,
    extract_context_tokens: int = 12000,
) -> AnalysisOutcome:
    """Create an analysis and run it up to the human decision (CLI and tests)."""
    analysis = await create_analysis(
        sessions, company_id=company_id, tender_id=tender_id, model_name=llm.model_name
    )
    deps = AgentDeps(
        llm=llm,
        sessions=sessions,
        tender_mcp=tender_mcp,
        company_mcp=company_mcp,
        checkpointer=checkpointer,
        events=events or NullEventBus(),
        extract_context_tokens=extract_context_tokens,
    )
    return await advance(analysis.id, deps)
