"""Nodes of the matching graph: load_company -> screen -> rerank.

The order is the point: free filters, then cheap similarity, and only then
the LLM, on at most `top_k` tenders, in one call.
"""

from decimal import Decimal
from typing import Any

from langgraph.runtime import Runtime

from agents.context import MatchContext, dumps_compact
from agents.nodes.common import inr
from agents.prompts import MATCH_RERANK
from agents.state import MatchState, ScoredMatch
from core.llm import LLMError
from mcp_servers.company_mcp.schemas import CompanyProfile, PastProjectInfo
from mcp_servers.tender_mcp.schemas import ScreenedTender

PAST_PROJECTS_SHOWN = 10


def profile_text(p: CompanyProfile, projects: list[PastProjectInfo]) -> str:
    """The text embedded for similarity: what the company does, in its words."""
    parts = [
        p.name,
        "Sectors: " + ", ".join(p.sectors) if p.sectors else "",
        "Products and services: " + ", ".join(p.keywords) if p.keywords else "",
        "Past work: " + "; ".join(pr.title for pr in projects) if projects else "",
    ]
    return ". ".join(x for x in parts if x)


def company_card(p: CompanyProfile, projects: list[PastProjectInfo]) -> str:
    return dumps_compact(
        {
            "name": p.name,
            "msme_category": p.msme_category,
            "sectors": p.sectors,
            "products_and_services": p.keywords,
            "operating_states": p.operating_states,
            "average_turnover": inr(p.average_turnover_last_3_fy)
            if p.average_turnover_last_3_fy
            else "unknown",
            "past_projects": [
                {
                    "title": pr.title,
                    "client": pr.client_type,
                    "value": inr(pr.value),
                    "completion_certificate": pr.has_completion_certificate,
                }
                for pr in projects
            ],
        }
    )


async def load_company(state: MatchState, runtime: Runtime[MatchContext]) -> dict[str, Any]:
    ctx = runtime.context
    cid = state["company_id"]
    profile = await ctx.tools.get_profile(cid, node="load_company")
    projects = await ctx.tools.get_past_projects(
        cid, node="load_company", limit=PAST_PROJECTS_SHOWN
    )
    history = await ctx.tools.get_match_history(cid, node="load_company")
    avg = profile.average_turnover_last_3_fy
    return {
        "profile_text": profile_text(profile, projects.projects),
        "company_card": company_card(profile, projects.projects),
        "states": profile.operating_states,
        # The company's own range wins. Otherwise cap at a multiple of turnover;
        # with no turnover on record, don't guess a ceiling, let similarity decide.
        "min_value": profile.min_tender_value,
        "max_value": profile.max_tender_value
        or (avg * Decimal(ctx.max_value_multiple) if avg else None),
        "exclude_tender_ids": history.scored_tender_ids,
    }


async def screen(state: MatchState, runtime: Runtime[MatchContext]) -> dict[str, Any]:
    ctx = runtime.context
    result = await ctx.tools.screen_tenders(
        state["profile_text"],
        node="screen",
        states=state.get("states", []),
        max_value=state.get("max_value"),
        min_value=state.get("min_value"),
        min_days_to_deadline=ctx.min_days_to_deadline,
        exclude_tender_ids=state.get("exclude_tender_ids", []),
        min_similarity=ctx.min_similarity,
        top_k=ctx.top_k,
    )
    return {"screen": result}


def tender_card(ref: str, t: ScreenedTender) -> str:
    lines = [
        f'<tender ref="{ref}">',
        f"Title: {t.title}",
        f"Buyer: {t.organization or 'not stated'}",
        f"Category: {t.category or 'not stated'}",
        f"Location: {t.location or 'not stated'}",
        f"Value: {inr(t.value_estimate) if t.value_estimate else 'not published'}",
        f"Days to deadline: {t.days_to_deadline if t.days_to_deadline is not None else 'unknown'}",
    ]
    if t.best_passage:
        lines.append(f"Passage (page {t.best_passage_page}): {t.best_passage}")
    lines.append("</tender>")
    return "\n".join(lines)


def _unranked(cands: dict[str, ScreenedTender]) -> list[ScoredMatch]:
    return [
        ScoredMatch(
            tender_id=t.tender_id,
            source_ref=t.source_ref,
            title=t.title,
            embedding_score=t.similarity,
            llm_score=None,
        )
        for t in cands.values()
    ]


async def rerank(state: MatchState, runtime: Runtime[MatchContext]) -> dict[str, Any]:
    ctx = runtime.context
    cands = {f"T{i}": t for i, t in enumerate(state["screen"].candidates, start=1)}
    if not cands:
        return {"scored": [], "prompt_chars": {"fixed": 0, "cards": 0}}

    cards = "\n\n".join(tender_card(ref, t) for ref, t in cands.items())
    variables = {"company": state["company_card"], "tenders": cards}
    spec = MATCH_RERANK.spec
    fixed = len(spec.system) + len(spec.render({**variables, "tenders": ""}))
    chars = {"fixed": fixed, "cards": len(cards)}
    try:
        result = await ctx.ask("rerank", spec, variables, MATCH_RERANK.output)
    except LLMError as exc:
        # Keep the embedding-ranked candidates: they're saved unranked and,
        # having no LLM score, are retried (not skipped) on the next run.
        return {"scored": _unranked(cands), "prompt_chars": chars, "errors": [f"rerank: {exc}"]}

    by_ref = {s.tender_ref.strip(): s for s in result.output.scores}
    scored = []
    for ref, t in cands.items():
        s = by_ref.get(ref)  # a ref the model skipped stays unranked; unknown refs are ignored
        scored.append(
            ScoredMatch(
                tender_id=t.tender_id,
                source_ref=t.source_ref,
                title=t.title,
                embedding_score=t.similarity,
                llm_score=s.score if s else None,
                reason=s.reason if s else None,
                concerns=s.concerns if s else [],
            )
        )
    return {"scored": scored, "prompt_chars": chars, "llm_usage": [result.usage]}
