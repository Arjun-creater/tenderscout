"""Phase 6: the matching funnel, end to end on the 31 labelled demo listings.

Real test DB, in-memory MCP servers, FakeEmbedder, scripted reranker.
"""

import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.match_cost import saved_fraction
from agents.match_runner import MatchOutcome, MatchSettings, run_matching
from agents.matching_graph import build_matching_graph
from core.embeddings import FakeEmbedder
from core.llm import LLMError
from core.llm.fake import FakeLLM
from db.models import AuditLog, Match, Tender
from ingestion.listing import ensure_listing_embeddings, listing_text
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from scripts.demo_listings import LISTINGS, seed_listings
from tests.conftest import McpTestClient, call_ok
from tests.match_fakes import cards, match_llm, skipping

pytestmark = pytest.mark.db

STATES = ["Delhi", "Haryana", "Uttar Pradesh"]
# 30 open listings (DEMO-L-31 is closed) + the 3 demo tenders from `make seed`.
OPEN = 33
# Dropped by SQL: 4 other states, 2 too large, 1 deadline too soon.
AFTER_FILTERS = OPEN - 7


@pytest.fixture
async def world(
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    embedder: FakeEmbedder,
) -> dict[str, uuid.UUID]:
    ids = await seed_listings(sessions)
    await ensure_listing_embeddings(sessions, embedder)
    return {**demo, **ids}


async def match(
    world: dict[str, uuid.UUID],
    mcp_deps: ServerDeps,
    sessions: async_sessionmaker[AsyncSession],
    llm: FakeLLM,
    **settings: Any,
) -> MatchOutcome:
    cfg = {"min_similarity": 0.0, **settings}
    return await run_matching(
        world["company"],
        llm=llm,
        sessions=sessions,
        tender_mcp=tender_server(mcp_deps),
        company_mcp=company_server(mcp_deps),
        settings=MatchSettings(**cfg),
    )


def test_graph_is_a_straight_funnel() -> None:
    edges = {(e.source, e.target) for e in build_matching_graph().get_graph().edges}
    assert edges == {
        ("__start__", "load_company"),
        ("load_company", "screen"),
        ("screen", "rerank"),
        ("rerank", "__end__"),
    }


async def test_listing_embeddings_are_filled_once(
    world: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession], embedder: FakeEmbedder
) -> None:
    assert await ensure_listing_embeddings(sessions, embedder) == 0  # all done by the fixture
    async with sessions() as s:
        t = await s.get(Tender, world["DEMO-L-03"])
    assert t is not None and t.listing_embedding is not None
    assert listing_text(t).startswith("Structured LAN cabling")


# --- screen_tenders: the cheap stages ---------------------------------------------------


async def test_sql_filters_remove_the_right_tenders(
    world: dict[str, uuid.UUID], tender_client: McpTestClient
) -> None:
    out = await call_ok(
        tender_client,
        "screen_tenders",
        {
            "profile_text": "IT hardware: desktop, laptop, UPS, networking",
            "states": STATES,
            "max_value": "26500000",  # 5 x ₹53 lakh
            "min_days_to_deadline": 3,
            "top_k": 50,
        },
    )
    assert (out["open_tenders"], out["after_filters"]) == (OPEN, AFTER_FILTERS)
    kept = {c["source_ref"] for c in out["candidates"]}
    for x in LISTINGS:
        if x.why.startswith("filter"):
            assert x.ref not in kept, x
    assert "DEMO-L-11" in kept  # "All India" passes the state filter
    assert "GEM/2026/B/7654399" in kept  # no value published: not "too big"
    sims = [c["similarity"] for c in out["candidates"]]
    assert sims == sorted(sims, reverse=True)


async def test_screen_excludes_ids_and_applies_similarity_floor(
    world: dict[str, uuid.UUID], tender_client: McpTestClient
) -> None:
    args = {"profile_text": "laptop desktop computers", "states": STATES, "top_k": 50}
    everything = await call_ok(tender_client, "screen_tenders", args)
    skip = [world["DEMO-L-01"], world["DEMO-L-05"]]
    fewer = await call_ok(
        tender_client, "screen_tenders", {**args, "exclude_tender_ids": [str(i) for i in skip]}
    )
    assert fewer["after_filters"] == everything["after_filters"] - 2
    assert {str(i) for i in skip}.isdisjoint(c["tender_id"] for c in fewer["candidates"])

    floor = await call_ok(tender_client, "screen_tenders", {**args, "min_similarity": 0.2})
    assert 0 < floor["after_embedding"] < floor["after_filters"]
    assert all(c["similarity"] >= 0.2 for c in floor["candidates"])


async def test_parsed_tender_gets_its_best_passage(
    world: dict[str, uuid.UUID], tender_client: McpTestClient
) -> None:
    out = await call_ok(
        tender_client,
        "screen_tenders",
        {"profile_text": "desktop computers installation warranty", "top_k": 50},
    )
    desk = next(c for c in out["candidates"] if c["source_ref"] == "DEMO-DESKTOPS-2026")
    assert desk["passage_similarity"] is not None and desk["best_passage"]
    assert len(desk["best_passage"]) <= 600 and desk["best_passage_page"] >= 1
    listing_only = next(c for c in out["candidates"] if c["source_ref"] == "DEMO-L-02")
    assert listing_only["passage_similarity"] is None and listing_only["best_passage"] is None


# --- the whole run ----------------------------------------------------------------------


async def test_funnel_sends_only_the_top_20_in_one_call(
    world: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    llm = match_llm()
    out = await match(world, mcp_deps, sessions, llm)
    r = out.run

    assert r.status == "completed"
    assert (r.open_tenders, r.after_filters, r.after_embedding) == (
        OPEN,
        AFTER_FILTERS,
        AFTER_FILTERS,
    )
    assert r.reranked == 20 and len(out.scored) == 20
    (call,) = llm.calls_for("match_rerank")  # one batched call
    sent = cards(call.variables["tenders"])
    assert len(sent) == 20
    assert "Kerala" not in call.user and "data centre" not in call.user  # filtered out: never sent
    assert "Sharma Electricals" in call.variables["company"]

    # Labelled relevant listings that reached the LLM score high; unrelated ones low.
    by_ref = {m.source_ref: m for m in out.scored}
    relevant = {x.ref for x in LISTINGS if x.relevant}
    for ref, m in by_ref.items():
        if ref in relevant:
            assert (m.llm_score or 0) >= 60, ref
    assert r.matched == sum(1 for m in out.scored if (m.llm_score or 0) >= 60)

    # Cost record: measured tokens, and a larger no-filter baseline.
    assert r.llm_calls == 1 and r.tokens_in > 0 and r.tokens_out > 0
    assert r.cost_usd == Decimal(0)  # FakeLLM is free
    assert r.baseline_tokens_in > r.tokens_in
    assert r.reference_model == "claude-opus-5-5"
    assert r.reference_cost_usd is not None and r.baseline_reference_cost_usd is not None
    assert r.baseline_reference_cost_usd > r.reference_cost_usd
    assert r.prompt_version == "match-v1" and r.model_name == "fake-llm"

    async with sessions() as s:
        rows = list(await s.scalars(select(Match).where(Match.company_id == world["company"])))
        audit = list(await s.scalars(select(AuditLog).where(AuditLog.run_id == str(r.id))))
    assert len(rows) == 20 and all(m.match_run_id == r.id for m in rows)
    assert {(a.node, a.tool) for a in audit} >= {
        ("load_company", "company-mcp.get_profile"),
        ("load_company", "company-mcp.get_match_history"),
        ("screen", "tender-mcp.screen_tenders"),
        ("rerank", "llm.match_rerank@v1"),
    }


async def test_daily_runs_only_pay_for_new_tenders(
    world: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await match(world, mcp_deps, sessions, match_llm())
    second = await match(world, mcp_deps, sessions, llm2 := match_llm())
    assert second.run.after_filters == AFTER_FILTERS - 20  # the 20 scored yesterday are skipped
    assert second.run.reranked == AFTER_FILTERS - 20
    first_ids = {m.tender_id for m in first.scored}
    assert first_ids.isdisjoint(m.tender_id for m in second.scored)

    third = await match(world, mcp_deps, sessions, llm3 := match_llm())
    r = third.run
    assert (r.after_filters, r.reranked, r.llm_calls, r.tokens_in) == (0, 0, 0, 0)
    assert not llm3.calls  # nothing new: no LLM call at all
    assert r.baseline_tokens_in > 0  # without filters we'd have paid again for all of them
    assert saved_fraction(0, r.baseline_tokens_in + r.baseline_tokens_out) == 1.0
    assert len(llm2.calls_for("match_rerank")) == 1


async def test_failed_rerank_keeps_candidates_and_retries_them(
    world: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    def down(variables: Mapping[str, str]) -> object:
        raise LLMError("provider overloaded")

    failed = await match(world, mcp_deps, sessions, match_llm(match_rerank=down))
    r = failed.run
    assert r.status == "partial" and r.error and "overloaded" in r.error
    assert r.reranked == 0 and r.llm_calls == 0
    assert len(failed.scored) == 20 and all(m.llm_score is None for m in failed.scored)

    retry = await match(world, mcp_deps, sessions, match_llm())
    assert retry.run.after_filters == AFTER_FILTERS  # unscored ones are not skipped
    assert {m.tender_id for m in failed.scored} <= {m.tender_id for m in retry.scored}
    async with sessions() as s:
        scored = await s.scalars(
            select(Match.llm_score).where(Match.company_id == world["company"])
        )
        assert all(x is not None for x in scored)  # upsert filled in the scores


async def test_skipped_and_invented_refs(
    world: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    out = await match(world, mcp_deps, sessions, match_llm(match_rerank=skipping({"T2", "T5"})))
    unranked = [m for m in out.scored if m.llm_score is None]
    assert len(unranked) == 2  # T2 and T5 stay unranked (retried tomorrow)
    assert len(out.scored) == 20  # T99 was ignored, nothing added


async def test_top_k_bounds_llm_work(
    world: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    out = await match(world, mcp_deps, sessions, llm := match_llm(), top_k=5)
    assert out.run.reranked == 5
    assert len(cards(llm.calls_for("match_rerank")[0].variables["tenders"])) == 5
