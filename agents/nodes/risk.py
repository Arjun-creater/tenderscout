"""risk_analyzer: risky contract clauses, each with a verified citation.

Runs in parallel with the checkers. It validates its own quotes (the
validate_citations node ran before it and only covers requirements).
"""

from typing import Any

from langgraph.runtime import Runtime

from agents.citations import CitationValidator
from agents.context import BidContext
from agents.nodes.common import inr
from agents.nodes.passages import retrieve_passages
from agents.prompts import RISK_ANALYSIS
from agents.state import BidState, Risk
from agents.tools import ToolCallError
from core.llm import LLMError

NODE = "risk_analyzer"

RISK_QUERIES = [
    "liquidated damages and penalty for delay",
    "performance security or performance bank guarantee",
    "payment terms and time of payment",
    "termination of contract",
    "blacklisting or debarment of the bidder",
    "warranty and onsite service obligations",
    "forfeiture of EMD or security deposit",
    "delivery and installation period",
]
RISK_BUDGET_TOKENS = 8000


async def risk_analyzer(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    ctx = runtime.context
    tender = state["tender"]
    try:
        passages = await retrieve_passages(
            ctx.tools,
            tender,
            node=NODE,
            queries=RISK_QUERIES,
            budget_tokens=min(RISK_BUDGET_TOKENS, ctx.extract_context_tokens),
            top_k=4,
        )
        if not passages.refs:
            return {"risks": []}
        result = await ctx.ask(
            NODE,
            RISK_ANALYSIS.spec,
            {
                "title": tender.title,
                "source_ref": tender.source_ref,
                "value": inr(tender.value_estimate) if tender.value_estimate else "not stated",
                "passages": passages.render(),
            },
            RISK_ANALYSIS.output,
        )
        risks = [
            Risk(
                id=f"K{i}",
                severity=r.severity,
                clause=r.clause,
                explanation=r.explanation,
                source_document_id=passages.document_of(r.chunk_ref),
                source_page=max(1, r.source_page),
                source_quote=r.source_quote,
            )
            for i, r in enumerate(result.output.risks, start=1)
        ]
        risks = await CitationValidator(ctx.tools, tender.tender_id, node=NODE).verify_all(risks)
    except (ToolCallError, LLMError) as exc:
        # The aggregator sees the error and will not recommend "bid" blind.
        return {"risks": [], "errors": [f"{NODE}: risk analysis failed: {exc}"]}
    return {"risks": risks, "llm_usage": [result.usage]}
