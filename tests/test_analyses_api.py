"""The analyses API: start, SSE progress, questions, decision.

The task queue is faked; the test itself plays the worker by calling
`advance()` with whatever the API enqueued, so the whole flow runs in one
process: HTTP -> queue -> graph -> Postgres + event stream -> HTTP.
"""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.checkpoint import make_serializer
from agents.runner import AgentDeps, advance
from agents.state import HumanInput
from apps.api.main import create_app
from core.config import get_settings
from core.events import InMemoryEventBus, get_event_bus
from core.tasks import FakeTaskQueue, get_task_queue
from db.models import Analysis, AuditLog, Tender, TenderDocument
from db.models.enums import AnalysisStatus, ParseStatus, TenderSource
from db.session import get_sessions
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from tests.api_auth import log_in_as_demo
from tests.bid_fakes import demo_llm

pytestmark = pytest.mark.db

DESKTOPS = "DEMO-DESKTOPS-2026"


class FailingQueue(FakeTaskQueue):
    def enqueue_analysis(self, analysis_id: uuid.UUID, human: dict[str, Any] | None = None) -> None:
        raise ConnectionError("redis down")


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def bus() -> InMemoryEventBus:
    return InMemoryEventBus()


@pytest.fixture
async def api(
    sessions: async_sessionmaker[AsyncSession], queue: FakeTaskQueue, bus: InMemoryEventBus
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    log_in_as_demo(app, sessions)
    app.dependency_overrides[get_sessions] = lambda: sessions
    app.dependency_overrides[get_task_queue] = lambda: queue
    app.dependency_overrides[get_event_bus] = lambda: bus
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def parse_sse(body: str) -> list[dict[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith(":"):
                continue  # keep-alive comment
            key, _, value = line.partition(": ")
            fields[key] = json.loads(value) if key == "data" else value
        if fields:
            events.append(fields)
    return events


async def set_status(
    sessions: async_sessionmaker[AsyncSession], analysis_id: uuid.UUID, status: AnalysisStatus
) -> None:
    async with sessions() as s, s.begin():
        row = await s.get(Analysis, analysis_id)
        assert row is not None
        row.status = status


async def start(api: AsyncClient, demo: dict[str, uuid.UUID]) -> uuid.UUID:
    r = await api.post(
        "/analyses", json={"tender_id": str(demo[DESKTOPS]), "company_id": str(demo["company"])}
    )
    assert r.status_code == 202, r.text
    return uuid.UUID(r.json()["analysis_id"])


# --- start ---------------------------------------------------------------------------


async def test_start_records_and_queues(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    analysis_id = await start(api, demo)
    assert queue.analyses == [(analysis_id, None)]
    async with sessions() as s:
        row = await s.get(Analysis, analysis_id)
    assert row is not None and row.status is AnalysisStatus.PENDING
    assert row.thread_id and row.prompt_version == "bid-v4"


@pytest.mark.parametrize("missing", ["tender_id", "company_id"])
async def test_start_unknown_ids_404(
    api: AsyncClient, demo: dict[str, uuid.UUID], missing: str
) -> None:
    body = {"tender_id": str(demo[DESKTOPS]), "company_id": str(demo["company"])}
    body[missing] = str(uuid.uuid4())
    assert (await api.post("/analyses", json=body)).status_code == 404


async def test_start_tender_without_parsed_document_409(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """No PDF and a PDF still being read need different actions: the 409 says which."""
    tender = demo["GEM/2026/B/7654399"]  # a portal listing, fetched without its PDF
    body = {"tender_id": str(tender), "company_id": str(demo["company"])}
    r = await api.post("/analyses", json=body)
    assert r.status_code == 409 and "has no PDF" in r.json()["detail"]

    async with sessions() as s, s.begin():
        s.add(
            TenderDocument(
                tender_id=tender,
                filename="t.pdf",
                file_key="k",
                sha256="0" * 64,
                parse_status=ParseStatus.PROCESSING,
            )
        )
    r = await api.post("/analyses", json=body)
    assert r.status_code == 409 and "still being read" in r.json()["detail"]
    assert queue.analyses == []


async def test_start_tender_with_a_public_pdf_link_202(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """GeM serves bid documents publicly: the worker downloads the PDF first."""
    tid = uuid.uuid4()
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                id=tid, source=TenderSource.GEM, source_ref="GEM/2026/B/1", title="t",
                source_url="https://bidplus.gem.gov.in/showbidDocument/1",
            )
        )  # fmt: skip
    body = {"tender_id": str(tid), "company_id": str(demo["company"])}
    r = await api.post("/analyses", json=body)
    assert r.status_code == 202 and len(queue.analyses) == 1


# --- questions and decision ----------------------------------------------------------


async def test_input_only_while_awaiting_decision(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    analysis_id = await start(api, demo)  # pending
    r = await api.post(
        f"/analyses/{analysis_id}/decision", json={"decision": "bid", "decided_by": "A"}
    )
    assert r.status_code == 409
    r = await api.post(f"/analyses/{analysis_id}/questions", json={"question": "EMD amount?"})
    assert r.status_code == 409
    assert (
        await api.post(f"/analyses/{uuid.uuid4()}/questions", json={"question": "x?x"})
    ).status_code == 404


async def test_question_is_queued_and_audited(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    analysis_id = await start(api, demo)
    await set_status(sessions, analysis_id, AnalysisStatus.AWAITING_DECISION)

    r = await api.post(
        f"/analyses/{analysis_id}/questions",
        json={"question": "  What is the EMD?  ", "asked_by": "Asha"},
    )
    assert r.status_code == 202
    qid = r.json()["question_id"]
    (_, human) = queue.analyses[-1]
    assert human == HumanInput(
        action="question", question="What is the EMD?", question_id=qid, by="Asha"
    ).model_dump(mode="json")

    # Now running: a second question (or a decision) must wait.
    again = await api.post(f"/analyses/{analysis_id}/questions", json={"question": "And the PBG?"})
    assert again.status_code == 409

    async with sessions() as s:
        audit = await s.scalar(select(AuditLog).where(AuditLog.analysis_id == analysis_id))
    assert audit is not None and audit.tool == "human.question"
    assert audit.input == {"question_id": qid, "question_chars": 16, "by": "Asha"}  # no text


async def test_decision_is_recorded_immediately(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    analysis_id = await start(api, demo)
    await set_status(sessions, analysis_id, AnalysisStatus.AWAITING_DECISION)

    r = await api.post(
        f"/analyses/{analysis_id}/decision",
        json={"decision": "no_bid", "decided_by": "Asha", "note": "Margins too thin"},
    )
    assert r.status_code == 202
    assert queue.analyses[-1][1] == {
        "action": "no_bid", "by": "Asha", "note": "Margins too thin",
        "question": None, "question_id": None,
    }  # fmt: skip
    view = (await api.get(f"/analyses/{analysis_id}")).json()
    assert (view["status"], view["decision"], view["decided_by"]) == ("running", "no_bid", "Asha")
    assert view["decided_at"] and view["decision_note"] == "Margins too thin"

    second = await api.post(
        f"/analyses/{analysis_id}/decision", json={"decision": "bid", "decided_by": "B"}
    )
    assert second.status_code == 409  # no double decisions


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "maybe", "decided_by": "A"},
        {"decision": "bid", "decided_by": "   "},
        {"decision": "bid"},
    ],
)
async def test_decision_validation(
    api: AsyncClient, demo: dict[str, uuid.UUID], body: dict[str, str]
) -> None:
    analysis_id = await start(api, demo)
    assert (await api.post(f"/analyses/{analysis_id}/decision", json=body)).status_code == 422


async def test_queue_outage_reverts_the_decision(
    sessions: async_sessionmaker[AsyncSession], demo: dict[str, uuid.UUID], bus: InMemoryEventBus
) -> None:
    app = create_app()
    log_in_as_demo(app, sessions)
    app.dependency_overrides[get_sessions] = lambda: sessions
    app.dependency_overrides[get_task_queue] = FailingQueue
    app.dependency_overrides[get_event_bus] = lambda: bus
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        r = await api.post(
            "/analyses", json={"tender_id": str(demo[DESKTOPS]), "company_id": str(demo["company"])}
        )
        assert r.status_code == 503
        async with sessions() as s:
            row = await s.scalar(select(Analysis).where(Analysis.tender_id == demo[DESKTOPS]))
        assert row is not None and row.status is AnalysisStatus.FAILED

        await set_status(sessions, row.id, AnalysisStatus.AWAITING_DECISION)
        r = await api.post(
            f"/analyses/{row.id}/decision", json={"decision": "bid", "decided_by": "A"}
        )
        assert r.status_code == 503
        view = (await api.get(f"/analyses/{row.id}")).json()
        assert view["status"] == "awaiting_decision" and view["decision"] is None


async def test_get_unknown_analysis_404(api: AsyncClient) -> None:
    assert (await api.get(f"/analyses/{uuid.uuid4()}")).status_code == 404
    assert (await api.get(f"/analyses/{uuid.uuid4()}/events")).status_code == 404


# --- SSE -----------------------------------------------------------------------------


async def test_sse_replays_and_resumes_after_last_event_id(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    bus: InMemoryEventBus,
) -> None:
    analysis_id = await start(api, demo)
    await bus.publish(analysis_id, "status", {"status": "running"})
    await bus.publish(analysis_id, "node", {"node": "load_tender"})
    await bus.publish(analysis_id, "awaiting_decision", {"status": "awaiting_decision"})
    await bus.publish(analysis_id, "status", {"status": "running"})  # a question was asked
    await bus.publish(analysis_id, "qa_answer", {"question_id": "q1"})
    await bus.publish(analysis_id, "awaiting_decision", {"status": "awaiting_decision"})

    r = await api.get(f"/analyses/{analysis_id}/events")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    # A historical awaiting_decision doesn't end the replay; the last one does.
    assert [e["event"] for e in events] == [
        "status", "node", "awaiting_decision", "status", "qa_answer", "awaiting_decision",
    ]  # fmt: skip
    assert events[1]["data"] == {"node": "load_tender"}

    # Reconnect (what EventSource does) with the id of the third event.
    r = await api.get(f"/analyses/{analysis_id}/events", headers={"Last-Event-ID": events[2]["id"]})
    assert [e["event"] for e in parse_sse(r.text)] == ["status", "qa_answer", "awaiting_decision"]


async def test_sse_falls_back_to_db_status_when_events_expired(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    analysis_id = await start(api, demo)
    await set_status(sessions, analysis_id, AnalysisStatus.COMPLETED)
    events = parse_sse((await api.get(f"/analyses/{analysis_id}/events")).text)
    assert [(e["event"], e["data"]["status"]) for e in events] == [("completed", "completed")]
    assert "id" not in events[0]  # synthetic: doesn't move the client's cursor


# --- the whole flow --------------------------------------------------------------------


async def test_full_flow_through_the_api(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    queue: FakeTaskQueue,
    bus: InMemoryEventBus,
    sessions: async_sessionmaker[AsyncSession],
    mcp_deps: ServerDeps,
) -> None:
    deps = AgentDeps(
        llm=demo_llm(),
        sessions=sessions,
        tender_mcp=tender_server(mcp_deps),
        company_mcp=company_server(mcp_deps),
        checkpointer=InMemorySaver(serde=make_serializer()),
        events=bus,
    )

    async def work() -> None:
        """The worker: run whatever the API queued."""
        while queue.analyses:
            analysis_id, human = queue.analyses.pop(0)
            await advance(analysis_id, deps, HumanInput.model_validate(human) if human else None)

    analysis_id = await start(api, demo)
    await work()
    events = parse_sse((await api.get(f"/analyses/{analysis_id}/events")).text)
    assert events[-1]["event"] == "awaiting_decision"
    assert "aggregator" in [e["data"].get("node") for e in events]
    cursor = events[-1]["id"]

    r = await api.post(
        f"/analyses/{analysis_id}/questions", json={"question": "What are the liquidated damages?"}
    )
    qid = r.json()["question_id"]
    await work()
    new = parse_sse(
        (await api.get(f"/analyses/{analysis_id}/events", headers={"Last-Event-ID": cursor})).text
    )
    answer = next(e for e in new if e["event"] == "qa_answer")
    assert answer["data"]["question_id"] == qid and answer["data"]["found"]
    assert new[-1]["event"] == "awaiting_decision"

    r = await api.post(
        f"/analyses/{analysis_id}/decision", json={"decision": "bid", "decided_by": "Asha"}
    )
    assert r.status_code == 202
    await work()

    view = (await api.get(f"/analyses/{analysis_id}")).json()
    assert view["status"] == "completed" and view["decision"] == "bid"
    assert view["recommendation"] == "needs_review" and view["score"] > 0
    assert len(view["qa"]) == 1 and view["qa"][0]["citations"][0]["citation_verified"]
    assert len(view["drafts"]) == 3 and view["checklist"]
    assert (
        parse_sse((await api.get(f"/analyses/{analysis_id}/events")).text)[-1]["event"]
        == "completed"
    )


# --- daily limits --------------------------------------------------------------------


async def test_analyses_per_day_are_capped(
    api: AsyncClient, demo: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_analyses_per_day", 2)
    await start(api, demo)
    await start(api, demo)
    r = await api.post(
        "/analyses", json={"tender_id": str(demo[DESKTOPS]), "company_id": str(demo["company"])}
    )
    assert r.status_code == 429
    assert "today's 2 analyses" in r.json()["detail"]


async def test_questions_per_day_are_capped(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "max_questions_per_day", 1)
    analysis_id = await start(api, demo)
    await set_status(sessions, analysis_id, AnalysisStatus.AWAITING_DECISION)
    ask = {"question": "What is the EMD?"}
    assert (await api.post(f"/analyses/{analysis_id}/questions", json=ask)).status_code == 202

    await set_status(sessions, analysis_id, AnalysisStatus.AWAITING_DECISION)
    r = await api.post(f"/analyses/{analysis_id}/questions", json=ask)
    assert r.status_code == 429 and "today's 1 questions" in r.json()["detail"]
