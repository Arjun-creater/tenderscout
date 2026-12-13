"""Phase 5: the human decision, questions, the bid path, and resuming runs.

Demo tender, in-memory MCP servers, real test DB, FakeLLM. The Postgres
checkpointer tests use the real test database's `langgraph` schema.
"""

import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.bid_graph import build_bid_graph
from agents.checkpoint import make_serializer, postgres_checkpointer
from agents.prompts.draft_documents_v1 import Draft, DraftOutput
from agents.runner import (
    AgentDeps,
    AnalysisOutcome,
    NotAwaitingInputError,
    advance,
    create_analysis,
)
from agents.state import NOT_FOUND_ANSWER, ChecklistStatus, HumanInput
from core.events import InMemoryEventBus
from core.llm.fake import FakeLLM
from db.models import Analysis, AuditLog
from db.models.enums import AnalysisStatus, HumanDecision
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from scripts.seed_demo import DEMO_GSTIN
from tests.bid_fakes import demo_llm, qa_fabricated, qa_not_found

pytestmark = pytest.mark.db

DESKTOPS = "DEMO-DESKTOPS-2026"


class Harness:
    """One analysis, driven the way the worker drives it."""

    def __init__(
        self,
        demo: dict[str, uuid.UUID],
        mcp_deps: ServerDeps,
        sessions: async_sessionmaker[AsyncSession],
        llm: FakeLLM,
        checkpointer: BaseCheckpointSaver | None = None,  # type: ignore[type-arg]
    ) -> None:
        self.demo = demo
        self.sessions = sessions
        self.events = InMemoryEventBus()
        self.deps = AgentDeps(
            llm=llm,
            sessions=sessions,
            tender_mcp=tender_server(mcp_deps),
            company_mcp=company_server(mcp_deps),
            # The strict serializer even in memory: a state type missing from
            # the allowlist fails these tests, not a resume in production.
            checkpointer=checkpointer or InMemorySaver(serde=make_serializer()),
            events=self.events,
        )
        self.analysis_id: uuid.UUID | None = None

    def with_llm(self, llm: FakeLLM) -> "Harness":
        self.deps = AgentDeps(**{**self.deps.__dict__, "llm": llm})
        return self

    async def start(self) -> AnalysisOutcome:
        row = await create_analysis(
            self.sessions,
            company_id=self.demo["company"],
            tender_id=self.demo[DESKTOPS],
            model_name="fake-llm",
        )
        self.analysis_id = row.id
        return await advance(row.id, self.deps)

    async def send(self, human: HumanInput | None) -> AnalysisOutcome:
        assert self.analysis_id is not None
        return await advance(self.analysis_id, self.deps, human)

    async def ask(self, question: str, qid: str | None = None) -> AnalysisOutcome:
        return await self.send(
            HumanInput(action="question", question=question, question_id=qid or str(uuid.uuid4()))
        )

    async def row(self) -> Analysis:
        async with self.sessions() as s:
            row = await s.get(Analysis, self.analysis_id)
        assert row is not None
        return row

    def event_names(self) -> list[str]:
        assert self.analysis_id is not None
        return [e.event for e in self.events.all(self.analysis_id)]


@pytest.fixture
def harness(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> Harness:
    return Harness(demo, mcp_deps, sessions, demo_llm())


# --- pausing and questions -----------------------------------------------------------


async def test_run_pauses_for_a_person_and_streams_progress(harness: Harness) -> None:
    out = await harness.start()

    assert out.status is AnalysisStatus.AWAITING_DECISION
    assert (await harness.row()).status is AnalysisStatus.AWAITING_DECISION
    names = harness.event_names()
    assert names[0] == "status" and names[-1] == "awaiting_decision"
    # Plain UUIDs, not asyncpg's subclass: the strict serializer only loads these.
    assert all(type(out.state[k]) is uuid.UUID for k in ("analysis_id", "company_id", "tender_id"))
    nodes = [e.data["node"] for e in harness.events.all(out.analysis_id) if e.event == "node"]
    assert nodes[:3] == ["load_tender", "extract_requirements", "validate_citations"]
    assert nodes[-1] == "aggregator"
    agg = next(e for e in harness.events.all(out.analysis_id) if e.data.get("node") == "aggregator")
    assert agg.data["recommendation"] == "needs_review" and agg.data["score"] > 0


async def test_question_is_answered_with_a_verified_page(harness: Harness) -> None:
    await harness.start()
    out = await harness.ask("What are the liquidated damages?", qid="q1")

    assert out.status is AnalysisStatus.AWAITING_DECISION  # back at the decision point
    (item,) = out.state["qa"]
    assert item.question_id == "q1" and item.found
    assert item.answer.startswith("0.5% of the order value")
    assert item.citations and all(c.citation_verified for c in item.citations)
    assert item.citations[0].source_page >= 1

    row = await harness.row()
    assert row.status is AnalysisStatus.AWAITING_DECISION
    assert row.qa[0]["found"] and row.qa[0]["citations"][0]["citation_verified"]
    answered = [e for e in harness.events.all(out.analysis_id) if e.event == "qa_answer"]
    assert answered[0].data["question_id"] == "q1"


async def test_fabricated_quote_means_not_found(harness: Harness) -> None:
    harness.with_llm(demo_llm(qa=qa_fabricated))
    await harness.start()
    out = await harness.ask("When will we be paid?")

    (item,) = out.state["qa"]
    assert not item.found
    assert item.answer == NOT_FOUND_ANSWER  # the invented "7 days" never reaches the user
    assert item.citations and not item.citations[0].citation_verified  # kept, marked failed
    assert item.note and "quote not found" in item.note


async def test_model_saying_not_found_is_passed_on(harness: Harness) -> None:
    harness.with_llm(demo_llm(qa=qa_not_found))
    await harness.start()
    out = await harness.ask("Is there a pre-bid meeting?")
    (item,) = out.state["qa"]
    assert (item.found, item.answer) == (False, NOT_FOUND_ANSWER)


async def test_several_questions_then_bid(harness: Harness) -> None:
    await harness.start()
    await harness.ask("What are the liquidated damages?")
    await harness.ask("What is the penalty cap?")
    out = await harness.send(HumanInput(action="bid", by="Asha (owner)", note="Go"))

    assert out.status is AnalysisStatus.COMPLETED
    assert len(out.state["qa"]) == 2
    assert out.state["decision"].decision is HumanDecision.BID

    drafts = {d.kind: d for d in out.state["drafts"]}
    assert set(drafts) == {"cover_letter", "compliance_statement", "declaration"}
    cover = drafts["cover_letter"]
    assert DEMO_GSTIN in cover.body
    assert cover.placeholders == ["[FILL: authorised signatory name]", "[FILL: date]"]
    assert cover.unsupported_facts == []  # the GSTIN matches the profile
    assert all(d.compliance_issues == [] for d in drafts.values())  # no blanket claims

    checklist = out.state["checklist"]
    assert [i.id for i in checklist] == [f"L{n}" for n in range(1, len(checklist) + 1)]
    assert {i.requirement_id for i in checklist if i.kind == "requirement"} == {
        r.id for r in out.state["requirements"]
    }
    iso = next(i for i in checklist if i.doc_type is not None)
    assert iso.status is ChecklistStatus.ACTION_NEEDED
    assert any(
        i.kind == "submission" and i.item.startswith("Submit the bid before") for i in checklist
    )
    assert any(i.kind == "risk" and "Termination" in i.item for i in checklist)

    row = await harness.row()
    assert row.status is AnalysisStatus.COMPLETED
    assert row.decision is HumanDecision.BID and row.decided_by == "Asha (owner)"
    assert row.decision_note == "Go" and row.decided_at is not None
    assert len(row.drafts) == 3 and len(row.checklist) == len(checklist) and len(row.qa) == 2
    assert harness.event_names()[-1] == "completed"


async def test_overclaiming_draft_is_flagged(harness: Harness) -> None:
    # The Phase 5 real run: "we meet the eligible criteria" with blockers open.
    seen: dict[str, str] = {}

    def overclaim(variables: Mapping[str, str]) -> DraftOutput:
        seen.update(variables)
        return DraftOutput(
            documents=[
                Draft(
                    kind="cover_letter",
                    title="Covering letter",
                    body="We confirm that we meet the eligible criteria. [FILL: signatory]",
                )
            ]
        )

    harness.with_llm(demo_llm(draft_documents=overclaim))
    await harness.start()
    out = await harness.send(HumanInput(action="bid", by="Asha"))

    # The drafter was told what isn't met (the expired ISO certificate, at least).
    assert "Valid ISO 9001 certificate" in seen["not_met"]
    (cover,) = out.state["drafts"]
    (issue,) = cover.compliance_issues
    assert "meet the eligible criteria" in issue
    row = await harness.row()
    assert row.drafts[0]["compliance_issues"] == [issue]


async def test_no_bid_ends_without_drafting(harness: Harness) -> None:
    await harness.start()
    out = await harness.send(HumanInput(action="no_bid", by="Asha"))

    assert out.status is AnalysisStatus.COMPLETED
    assert out.state["decision"].decision is HumanDecision.NO_BID
    assert "drafts" not in out.state and "checklist" not in out.state
    llm = harness.deps.llm
    assert isinstance(llm, FakeLLM) and not llm.calls_for("draft_documents")


async def test_every_new_tool_call_is_audited(harness: Harness) -> None:
    out = await harness.start()
    await harness.ask("What are the liquidated damages?")
    await harness.send(HumanInput(action="bid", by="Asha"))

    async with harness.sessions() as s:
        audit = list(
            await s.scalars(select(AuditLog).where(AuditLog.analysis_id == out.analysis_id))
        )
    by_node: dict[str | None, set[str]] = {}
    for a in audit:
        by_node.setdefault(a.node, set()).add(a.tool)
    assert {"tender-mcp.get_tender_chunks", "llm.qa@v1"} <= by_node["qa_node"]
    assert {
        "company-mcp.get_profile",
        "tender-mcp.get_tender_chunks",
        "llm.draft_documents@v2",
    } <= by_node["draft_documents"]
    assert {a.run_id for a in audit} == {out.run_id}


# --- robustness ----------------------------------------------------------------------


async def test_redelivered_input_is_applied_once(harness: Harness) -> None:
    """Celery may deliver a task twice (acks_late after a worker crash)."""
    await harness.start()
    await harness.ask("What are the liquidated damages?", qid="q1")
    again = await harness.ask("What are the liquidated damages?", qid="q1")
    assert len(again.state["qa"]) == 1

    await harness.send(HumanInput(action="bid", by="Asha"))
    twice = await harness.send(HumanInput(action="bid", by="Asha"))
    assert twice.status is AnalysisStatus.COMPLETED
    llm = harness.deps.llm
    assert isinstance(llm, FakeLLM) and len(llm.calls_for("draft_documents")) == 1


async def test_input_for_a_finished_run_is_rejected(harness: Harness) -> None:
    await harness.start()
    await harness.send(HumanInput(action="no_bid"))
    with pytest.raises(NotAwaitingInputError):
        await harness.ask("Too late?")


async def test_crashed_run_continues_from_its_checkpoint(harness: Harness) -> None:
    """A worker dies while drafting; the retry picks up where it stopped."""

    def crash(variables: Mapping[str, str]) -> Any:
        raise RuntimeError("worker killed")

    await harness.start()
    harness.with_llm(demo_llm(draft_documents=crash))
    with pytest.raises(RuntimeError, match="worker killed"):
        await harness.send(HumanInput(action="bid", by="Asha"))
    assert (await harness.row()).status is AnalysisStatus.FAILED
    assert harness.event_names()[-1] == "failed"

    harness.with_llm(demo_llm())
    out = await harness.send(None)  # what a redelivered task does
    assert out.status is AnalysisStatus.COMPLETED
    assert len(out.state["drafts"]) == 3
    assert (await harness.row()).error is None
    llm = harness.deps.llm
    # Only the unfinished work ran again: no re-extraction, no repeat checks.
    assert isinstance(llm, FakeLLM)
    assert [c.prompt.ref for c in llm.calls] == ["draft_documents@v2"]


# --- Postgres checkpointer -----------------------------------------------------------


@pytest.fixture
def checkpoint_url(migrated_db_url: str) -> str:
    return (
        make_url(migrated_db_url).set(drivername="postgresql").render_as_string(hide_password=False)
    )


@pytest.fixture
async def pg_threads(checkpoint_url: str) -> AsyncIterator[list[str]]:
    """Thread ids to delete from the checkpoint tables after the test."""
    threads: list[str] = []
    yield threads
    async with postgres_checkpointer(checkpoint_url) as saver:
        for t in threads:
            await saver.adelete_thread(t)


async def test_paused_run_resumes_from_postgres_in_a_new_process(
    demo: dict[str, uuid.UUID],
    mcp_deps: ServerDeps,
    sessions: async_sessionmaker[AsyncSession],
    checkpoint_url: str,
    pg_threads: list[str],
) -> None:
    # Day 1: a worker runs the analysis to the decision point and exits.
    async with postgres_checkpointer(checkpoint_url) as saver:
        day1 = Harness(demo, mcp_deps, sessions, demo_llm(), checkpointer=saver)
        paused = await day1.start()
    pg_threads.append(paused.run_id)
    assert paused.status is AnalysisStatus.AWAITING_DECISION

    # Days later: a different worker, new connection, new graph, new clients.
    async with postgres_checkpointer(checkpoint_url) as saver:
        snap = await build_bid_graph(saver).aget_state(
            {"configurable": {"thread_id": paused.run_id}}
        )
        # The strict serializer restored every model exactly (allowlist complete).
        assert snap.values["requirements"] == paused.state["requirements"]
        assert snap.values["assessment"] == paused.state["assessment"]
        assert snap.values["tender"] == paused.state["tender"]
        assert snap.values["llm_usage"] == paused.state["llm_usage"]

        day2 = Harness(demo, mcp_deps, sessions, demo_llm(), checkpointer=saver)
        day2.analysis_id = paused.analysis_id
        await day2.ask("What are the liquidated damages?")
        done = await day2.send(HumanInput(action="bid", by="Asha"))

    assert done.status is AnalysisStatus.COMPLETED
    assert done.state["qa"][0].found and len(done.state["drafts"]) == 3
    llm = day2.deps.llm
    assert isinstance(llm, FakeLLM)
    assert "extract_requirements@v3" not in [c.prompt.ref for c in llm.calls]  # nothing redone
