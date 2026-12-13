"""The serial part of the bid graph.

load_tender, extract_requirements, validate_citations, reconcile_requirements.
"""

import logging
from typing import Any

from langgraph.runtime import Runtime

from agents.citations import CitationValidator
from agents.context import BidContext
from agents.nodes.passages import retrieve_passages
from agents.prompts import EXTRACT_REQUIREMENTS
from agents.prompts.extract_requirements_v3 import ExtractedRequirement
from agents.reconcile import reconcile
from agents.state import BidState, Requirement
from db.models.enums import ParseStatus, TenderDocKind
from mcp_servers.tender_mcp.schemas import ChunkHit

log = logging.getLogger(__name__)


class AnalysisError(Exception):
    """The analysis can't proceed (e.g. the tender has no parsed documents)."""


async def load_tender(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    tender = await runtime.context.tools.get_tender(state["tender_id"], node="load_tender")
    parsed = [d for d in tender.documents if d.parse_status == ParseStatus.PARSED]
    if not parsed:
        raise AnalysisError(
            f"Tender {tender.source_ref} has no parsed documents yet; "
            "upload the tender PDF or wait for parsing to finish."
        )
    warnings = [
        f"{d.filename} is {d.parse_status}; the analysis does not include it."
        for d in tender.documents
        if d.parse_status != ParseStatus.PARSED
    ]
    return {"tender": tender, "errors": warnings}


# One focused query per topic: retrieval works far better on a narrow
# question than on "find all requirements". English + the terms Indian
# tenders actually use (EMD, Udyam, OEM, PQ).
EXTRACTION_QUERIES = [
    "eligibility criteria and pre-qualification conditions for bidders",
    "minimum average annual turnover of the bidder in the last financial years",
    "net worth of the bidder",
    "experience of similar work completed orders of value",
    "certificates and registrations the bidder must hold: GST, PAN, ISO",
    "documents to be uploaded along with the bid",
    "Micro and Small Enterprises Udyam exemption from EMD",
    "OEM authorisation from the manufacturer",
    "local office or service centre requirement",
]


def _to_requirement(n: int, x: ExtractedRequirement, refs: dict[str, ChunkHit]) -> Requirement:
    hit = refs.get(x.chunk_ref.strip())
    return Requirement(
        id=f"R{n}",
        category=x.category,
        text=x.text,
        mandatory=x.mandatory,
        source_document_id=hit.document_id if hit else None,
        source_page=max(1, x.source_page),
        source_quote=x.source_quote,
        # Trust the document kind over the model's flag when we know it.
        from_corrigendum=(
            hit.document_kind == TenderDocKind.CORRIGENDUM if hit else x.from_corrigendum
        ),
        min_turnover_inr=x.min_turnover_inr,
        turnover_years=x.turnover_years,
        min_net_worth_inr=x.min_net_worth_inr,
        min_similar_projects=x.min_similar_projects,
        min_project_value_inr=x.min_project_value_inr,
        experience_years=x.experience_years,
        government_clients_only=x.government_clients_only,
        similar_work=x.similar_work,
        doc_type=x.doc_type,
        conflict_label=(x.conflict_group or "").strip() or None,
        alternative_group=(x.alternative_group or "").strip() or None,
        waived_for=x.waived_for,
    )


async def extract_requirements(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    ctx = runtime.context
    tender = state["tender"]
    passages = await retrieve_passages(
        ctx.tools,
        tender,
        node="extract_requirements",
        queries=EXTRACTION_QUERIES,
        budget_tokens=ctx.extract_context_tokens,
    )
    if not passages.refs:
        raise AnalysisError(f"No text could be retrieved for tender {tender.source_ref}.")

    result = await ctx.ask(
        "extract_requirements",
        EXTRACT_REQUIREMENTS.spec,
        {
            "title": tender.title,
            "source_ref": tender.source_ref,
            "organization": tender.organization or "not stated",
            "deadline": (
                tender.bid_deadline.date().isoformat() if tender.bid_deadline else "not stated"
            ),
            "passages": passages.render(),
        },
        EXTRACT_REQUIREMENTS.output,
    )
    reqs = [
        _to_requirement(i, x, passages.refs)
        for i, x in enumerate(result.output.requirements, start=1)
    ]
    if passages.dropped:
        # Normal for long tenders; the budget keeps cost bounded. Logged, not an error.
        log.info("extraction: %d passages over the token budget", passages.dropped)
    return {"requirements": reqs, "llm_usage": [result.usage]}


async def validate_citations(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    validator = CitationValidator(
        runtime.context.tools, state["tender_id"], node="validate_citations"
    )
    # Returning the key overwrites it (no reducer on `requirements`).
    return {"requirements": await validator.verify_all(state.get("requirements", []))}


async def reconcile_requirements(state: BidState) -> dict[str, Any]:
    """Apply corrigenda, drop duplicates and link contradictions, in code
    (agents/reconcile.py). After validate_citations, because a corrigendum
    whose quote failed verification must not override anything."""
    reqs = reconcile(state.get("requirements", []))
    replaced = sum(1 for r in reqs if not r.active)
    conflicting = sum(1 for r in reqs if r.conflicts_with)
    if replaced or conflicting:
        log.info("reconcile: %d replaced, %d in contradictions", replaced, conflicting)
    return {"requirements": reqs}
