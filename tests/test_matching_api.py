"""Matching endpoints, and the beat schedule that drives matching daily."""

import uuid
from collections.abc import AsyncIterator

import pytest
from celery.schedules import crontab
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.match_runner import MatchSettings, run_matching
from apps.api.main import create_app
from apps.worker.celery_app import celery_app
from core.embeddings import FakeEmbedder
from core.tasks import FakeTaskQueue, get_task_queue
from db.session import get_sessions
from ingestion.listing import ensure_listing_embeddings
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from scripts.demo_listings import seed_listings
from tests.api_auth import log_in_as_demo
from tests.match_fakes import match_llm


def test_beat_runs_fetch_then_matching_then_digest() -> None:
    sched = celery_app.conf.beat_schedule
    jobs = {v["task"]: v["schedule"] for v in sched.values()}
    assert jobs["fetch_tenders"] == crontab(hour=11, minute=45)
    assert jobs["match_all_companies"] == crontab(hour=12, minute=45)
    assert jobs["send_digests"] == crontab(hour=13, minute=15)
    assert str(celery_app.conf.timezone) == "Asia/Kolkata"
    celery_app.loader.import_default_modules()  # what the worker does at start-up
    assert {"run_matching", "match_all_companies", "send_digests"} <= set(celery_app.tasks)


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
async def api(
    sessions: async_sessionmaker[AsyncSession], queue: FakeTaskQueue
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    log_in_as_demo(app, sessions)
    app.dependency_overrides[get_sessions] = lambda: sessions
    app.dependency_overrides[get_task_queue] = lambda: queue
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.db
async def test_trigger_run(
    api: AsyncClient, demo: dict[str, uuid.UUID], queue: FakeTaskQueue
) -> None:
    r = await api.post("/matching/runs", json={"company_id": str(demo["company"])})
    assert r.status_code == 202 and queue.matching == [demo["company"]]
    assert (
        await api.post("/matching/runs", json={"company_id": str(uuid.uuid4())})
    ).status_code == 404


@pytest.mark.db
async def test_runs_savings_and_matches(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    mcp_deps: ServerDeps,
    embedder: FakeEmbedder,
) -> None:
    await seed_listings(sessions)
    await ensure_listing_embeddings(sessions, embedder)
    for _ in range(2):  # day 1 and day 2
        await run_matching(
            demo["company"],
            llm=match_llm(),
            sessions=sessions,
            tender_mcp=tender_server(mcp_deps),
            company_mcp=company_server(mcp_deps),
            settings=MatchSettings(min_similarity=0.0),
        )

    runs = (await api.get("/matching/runs", params={"company_id": str(demo["company"])})).json()
    assert len(runs) == 2
    day2, day1 = runs  # newest first
    assert day1["reranked"] == 20 and day2["reranked"] == day1["after_filters"] - 20
    assert 0 < day1["tokens_saved_fraction"] < 1

    s = (await api.get("/matching/savings")).json()
    assert s["runs"] == 2 and s["tenders_sent_to_llm"] == day1["reranked"] + day2["reranked"]
    assert s["tokens"] < s["baseline_tokens"] and s["tokens_saved_fraction"] > 0
    assert s["reference_model"] == "claude-opus-5-5"
    assert float(s["baseline_reference_cost_usd"]) > float(s["reference_cost_usd"])

    url = f"/companies/{demo['company']}/matches"
    good = (await api.get(url, params={"min_score": 60})).json()
    assert good and all(m["llm_score"] >= 60 for m in good)
    scores = [m["llm_score"] for m in good]
    assert scores == sorted(scores, reverse=True)
    assert len((await api.get(url)).json()) > len(good)
    assert (await api.get(f"/companies/{uuid.uuid4()}/matches")).status_code == 404
