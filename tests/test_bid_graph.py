"""The bid-analysis graph end to end: demo tender, in-memory MCP servers,
real test DB, FakeLLM. No network, no API key."""

import uuid
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.bid_graph import PARALLEL_BRANCHES, build_bid_graph
from agents.checkpoint import make_serializer
from agents.nodes.load import AnalysisError
from agents.prompts import PROMPT_SET
from agents.prompts.extract_requirements_v3 import ExtractionOutput
from agents.runner import AnalysisOutcome, run_bid_analysis
from agents.state import CheckStatus, RequirementCategory
from core.llm import LLMRefusalError
from core.llm.fake import FakeLLM
from db.models import Analysis, AuditLog, DocumentFlag
from db.models.enums import AnalysisStatus, CompanyDocType, Recommendation
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from tests.bid_fakes import (
    Q_TURNOVER_ANNEXURE,
    demo_llm,
    desktops_extraction,
    requirement,
)

pytestmark = pytest.mark.db

DESKTOPS = "DEMO-DESKTOPS-2026"


async def run(
    demo: dict[str, uuid.UUID],
    mcp_deps: ServerDeps,
    sessions: async_sessionmaker[AsyncSession],
    llm: FakeLLM,
    tender: str = DESKTOPS,
    **kw: Any,
) -> AnalysisOutcome:
    kw.setdefault("checkpointer", InMemorySaver(serde=make_serializer()))
    return await run_bid_analysis(
        company_id=demo["company"],
        tender_id=demo[tender],
        llm=llm,
        sessions=sessions,
        tender_mcp=tender_server(mcp_deps),
        company_mcp=company_server(mcp_deps),
        **kw,
    )


def test_graph_shape() -> None:
    graph = build_bid_graph().get_graph()
    edges = {(e.source, e.target) for e in graph.edges}
    assert ("validate_citations", "reconcile_requirements") in edges
    for branch in PARALLEL_BRANCHES:
        assert ("reconcile_requirements", branch) in edges
        assert (branch, "aggregator") in edges
    assert ("__start__", "load_tender") in edges
    assert ("aggregator", "human_decision") in edges
    # human_decision routes with Command(goto=...): edges come from its annotation
    for target in ("qa_node", "draft_documents", "compliance_checklist", "__end__"):
        assert ("human_decision", target) in edges
    assert ("qa_node", "human_decision") in edges


async def test_full_run_on_demo_tender(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    llm = demo_llm()
    out = await run(demo, mcp_deps, sessions, llm)
    state = out.state

    # Value / client-type filters ran in code before the LLM: the ₹9 lakh
    # private project never reached the similarity prompt.
    (sim,) = llm.calls_for("experience_similarity")
    assert "GNCTD" in sim.variables["projects"]
    assert "Northern Railway" in sim.variables["projects"]
    assert "Private hospital" not in sim.variables["projects"]

    reqs = {r.id: r for r in state["requirements"]}
    assert len(reqs) == 6
    assert all(r.citation_verified for r in reqs.values()), [
        (r.id, r.source_page, r.source_quote) for r in reqs.values() if not r.citation_verified
    ]
    assert reqs["R1"].from_corrigendum  # derived from the cited document's kind

    # Every requirement got exactly one result, from all four branches + manual.
    results = {r.requirement_id: r for r in state["results"]}
    assert len(state["results"]) == len(reqs) == len(results)
    status = {rid: r.status for rid, r in results.items()}
    assert status == {
        "R1": CheckStatus.MET,  # ₹53 lakh average >= ₹40 lakh (corrigendum)
        "R2": CheckStatus.MET,  # GNCTD ₹26L + Northern Railway ₹21L, both certified
        "R3": CheckStatus.MISSING_DOC,  # ISO expired 30 days ago
        "R4": CheckStatus.MET,  # GST
        "R5": CheckStatus.MET,  # Udyam (optional)
        "R6": CheckStatus.UNCLEAR,  # service centre: not auto-checkable
    }
    assert results["R6"].checker == "manual"
    assert {r.checker for r in state["results"]} == {
        "financial", "experience", "certificate", "manual"
    }  # fmt: skip

    risks = state["risks"]
    assert [k.clause for k in risks] == ["Liquidated damages", "Termination without compensation"]
    assert all(k.citation_verified for k in risks)

    a = out.assessment
    assert a.recommendation is Recommendation.NEEDS_REVIEW
    assert [m.doc_type for m in a.missing_documents] == [CompanyDocType.ISO]
    assert a.high_risks == ["K2"]
    # weights: R1-R4, R6 mandatory (2), R5 optional (1). Values: met 1, missing/unclear 0.5
    assert a.score == pytest.approx(100 * (2 + 2 + 1 + 2 + 1 + 1) / 11, abs=0.1)


async def test_run_is_saved_with_model_prompt_and_audit(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    out = await run(demo, mcp_deps, sessions, demo_llm())

    async with sessions() as s:
        row = await s.get(Analysis, out.analysis_id)
        assert row is not None
        assert row.status is AnalysisStatus.AWAITING_DECISION
        assert row.model_name == "fake-llm"
        assert row.prompt_version == PROMPT_SET
        assert row.thread_id == out.run_id
        assert row.recommendation is Recommendation.NEEDS_REVIEW
        assert row.score == out.assessment.score
        assert len(row.requirements) == 6 and len(row.check_results) == 6
        assert all(r["source_page"] >= 1 and r["source_quote"] for r in row.requirements)
        assert row.missing_documents[0]["doc_type"] == "iso"
        assert row.reasons and row.summary

        audit = list(
            await s.scalars(select(AuditLog).where(AuditLog.analysis_id == out.analysis_id))
        )
        flags = list(
            await s.scalars(select(DocumentFlag).where(DocumentFlag.analysis_id == out.analysis_id))
        )

    assert {a.run_id for a in audit} == {out.run_id}
    by_tool: dict[str, set[str | None]] = {}
    for a in audit:
        by_tool.setdefault(a.tool, set()).add(a.node)
    # MCP calls, audited by the servers, tagged with the calling node via _meta
    assert by_tool["tender-mcp.get_tender"] == {"load_tender"}
    assert {"extract_requirements", "validate_citations", "risk_analyzer"} <= by_tool[
        "tender-mcp.get_tender_chunks"
    ]
    assert by_tool["company-mcp.get_profile"] == {"financial_checker"}
    assert by_tool["company-mcp.list_documents"] == {"certificate_checker"}
    assert by_tool["company-mcp.get_past_projects"] == {"experience_checker"}
    assert by_tool["company-mcp.flag_missing_document"] == {"certificate_checker"}
    # LLM calls, audited by BidContext.ask, with model, tokens and cost
    llm_rows = [a for a in audit if a.tool.startswith("llm.")]
    assert {a.tool for a in llm_rows} == {
        "llm.extract_requirements@v3",
        "llm.experience_similarity@v1",
        "llm.risk_analysis@v1",
    }
    assert all(a.model_name == "fake-llm" and a.tokens_in and a.cost_usd == 0 for a in llm_rows)
    assert all("passages" not in str(a.input) or "variable_chars" in a.input for a in llm_rows)

    assert [f.doc_type for f in flags] == [CompanyDocType.ISO]


async def test_extraction_gets_retrieved_passages_not_the_whole_tender(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    # Only what was *sent* matters here, so the scripted answer is empty.
    llm = demo_llm(extract_requirements=ExtractionOutput(requirements=[]))
    await run(demo, mcp_deps, sessions, llm, extract_context_tokens=300)

    (call,) = llm.calls_for("extract_requirements")
    passages = call.variables["passages"]
    # Budget respected (corrigenda are always included, so allow their size).
    assert len(passages) // 4 < 300 + 200
    # Corrigenda come first: they override the original.
    assert passages.startswith('<passage ref="C1" document="corrigendum"')


async def test_fabricated_quote_is_flagged_and_blocks_a_bid(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    def extraction(variables: Any) -> ExtractionOutput:
        good = desktops_extraction(variables).requirements[0]
        fake = good.model_copy(
            update={"source_quote": "turnover of the bidder shall be Rs. 10 Crore"}
        )
        return ExtractionOutput(requirements=[fake])

    out = await run(demo, mcp_deps, sessions, demo_llm(extract_requirements=extraction))

    (req,) = out.state["requirements"]
    assert req.citation_verified is False
    assert out.assessment.unverified_citations == ["R1"]
    assert out.assessment.recommendation is Recommendation.NEEDS_REVIEW


async def test_verified_unmet_mandatory_requirement_means_no_bid(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    # The annexure's table says ₹2 crore; the company averages ₹53 lakh.
    def extraction(variables: Any) -> ExtractionOutput:
        return ExtractionOutput(
            requirements=[
                requirement(
                    variables["passages"],
                    Q_TURNOVER_ANNEXURE,
                    RequirementCategory.FINANCIAL,
                    "Average annual turnover of Rs. 2 crore over 3 FY.",
                    min_turnover_inr=20_000_000,
                    turnover_years=3,
                )
            ]
        )

    llm = demo_llm(extract_requirements=extraction)
    out = await run(demo, mcp_deps, sessions, llm)

    (req,) = out.state["requirements"]
    assert req.citation_verified  # a quote from a Markdown table row
    assert out.state["results"][0].status is CheckStatus.NOT_MET
    assert out.assessment.recommendation is Recommendation.NO_BID
    assert "below" in out.assessment.reasons[0]


async def test_turnover_replaced_by_the_corrigendum_is_not_a_blocker(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    # The Phase 5 real run: the model kept the annexure's ₹2 crore next to the
    # corrigendum's ₹40 lakh, and the checklist showed both. Code now drops it.
    def extraction(variables: Any) -> ExtractionOutput:
        out = desktops_extraction(variables)
        out.requirements.append(
            requirement(
                variables["passages"],
                Q_TURNOVER_ANNEXURE,
                RequirementCategory.FINANCIAL,
                "Average annual turnover of Rs. 2 crore over 3 FY.",
                min_turnover_inr=20_000_000,
                turnover_years=3,
            )
        )
        return out

    out = await run(demo, mcp_deps, sessions, demo_llm(extract_requirements=extraction))

    reqs = {r.id: r for r in out.state["requirements"]}
    assert reqs["R1"].from_corrigendum and reqs["R1"].active
    assert reqs["R7"].superseded_by == "R1"
    assert "R7" not in {r.requirement_id for r in out.state["results"]}  # never checked
    assert out.assessment.superseded == ["R7"]
    assert out.assessment.recommendation is Recommendation.NEEDS_REVIEW  # as without R7
    assert not any("below" in r for r in out.assessment.reasons)


async def test_failed_branch_degrades_to_unclear_not_crash(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    def refuse(variables: Any) -> Any:
        raise LLMRefusalError("cyber")

    llm = demo_llm(experience_similarity=refuse, risk_analysis=refuse)
    out = await run(demo, mcp_deps, sessions, llm)

    results = {r.requirement_id: r for r in out.state["results"]}
    assert results["R2"].status is CheckStatus.UNCLEAR
    assert "failed" in results["R2"].reason
    assert out.state["risks"] == []
    assert len(out.state["errors"]) == 2
    assert out.assessment.recommendation is Recommendation.NEEDS_REVIEW
    # The failed LLM calls are in audit_log with their error.
    async with sessions() as s:
        failed = list(
            await s.scalars(
                select(AuditLog).where(
                    AuditLog.analysis_id == out.analysis_id, AuditLog.error.is_not(None)
                )
            )
        )
    assert {a.tool for a in failed} == {"llm.experience_similarity@v1", "llm.risk_analysis@v1"}


async def test_tender_without_documents_fails_cleanly(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    with pytest.raises(AnalysisError, match="no parsed documents"):
        await run(demo, mcp_deps, sessions, demo_llm(), tender="GEM/2026/B/7654399")

    async with sessions() as s:
        row = await s.scalar(
            select(Analysis).where(Analysis.tender_id == demo["GEM/2026/B/7654399"])
        )
    assert row is not None
    assert row.status is AnalysisStatus.FAILED
    assert row.error and "no parsed documents" in row.error


async def test_state_survives_checkpointing(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """The run pauses at human_decision with its state checkpointed."""
    saver = InMemorySaver(serde=make_serializer())
    out = await run(demo, mcp_deps, sessions, demo_llm(), checkpointer=saver)

    snapshot = await build_bid_graph(saver).aget_state({"configurable": {"thread_id": out.run_id}})
    restored = snapshot.values
    assert restored["assessment"] == out.assessment
    assert restored["requirements"] == out.state["requirements"]
    assert len(restored["results"]) == len(out.state["results"])
    assert snapshot.next == ("human_decision",)  # paused, not finished
    assert out.status is AnalysisStatus.AWAITING_DECISION
    (pending,) = snapshot.interrupts
    assert pending.value["awaiting"] == "decision"
    assert pending.value["recommendation"] == Recommendation.NEEDS_REVIEW
