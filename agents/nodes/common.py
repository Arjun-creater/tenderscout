"""Helpers shared by the nodes."""

from datetime import UTC, date, datetime
from decimal import Decimal

from agents.context import BidContext
from agents.state import BidState, Checker, CheckResult, CheckStatus, Requirement
from mcp_servers.tender_mcp.schemas import TenderDetail

LAKH = Decimal(100_000)
CRORE = Decimal(10_000_000)


def reference_date(tender: TenderDetail | None) -> date:
    """Date eligibility is judged on: the bid deadline (certificates must be
    valid then, experience windows end then), or today if none is published."""
    if tender and tender.bid_deadline:
        return tender.bid_deadline.astimezone(UTC).date()
    return datetime.now(UTC).date()


def inr(amount: Decimal | int | float) -> str:
    """₹ in the units tenders use: 53.0 lakh, 2.00 crore."""
    a = Decimal(str(amount))
    if a >= CRORE:
        return f"₹{a / CRORE:.2f} crore"
    if a >= LAKH:
        return f"₹{a / LAKH:.1f} lakh"
    return f"₹{a:,.0f}"


def requirements_of(state: BidState, *categories: str) -> list[Requirement]:
    """Requirements a checker must check: the category's, minus any replaced by a
    corrigendum or duplicated (agents/reconcile.py)."""
    return [r for r in state.get("requirements", []) if r.category in categories and r.active]


def failed_check(reqs: list[Requirement], checker: Checker, exc: Exception) -> list[CheckResult]:
    """A checker that crashed degrades to 'unclear' for its requirements.

    One failing branch (a tool timeout, an LLM error) must not throw away
    the other three branches' work; the aggregator turns 'unclear' into
    'needs_review', so nothing is silently treated as met.
    """
    reason = f"Automatic check failed ({type(exc).__name__}); check manually."
    return [CheckResult.for_requirement(r, checker, CheckStatus.UNCLEAR, reason) for r in reqs]


async def flag_missing_documents(
    ctx: BidContext, state: BidState, results: list[CheckResult], reqs: list[Requirement], node: str
) -> None:
    """Record a document flag (company-mcp) for each distinct missing document."""
    by_id = {r.id: r for r in reqs}
    done: set[str] = set()
    for res in results:
        if res.status is not CheckStatus.MISSING_DOC or res.missing_doc_type is None:
            continue
        if res.missing_doc_type in done:
            continue
        done.add(res.missing_doc_type)
        req = by_id[res.requirement_id]
        await ctx.tools.flag_missing_document(
            state["company_id"],
            res.missing_doc_type,
            f"{res.reason} Tender requirement: {req.text} (page {req.source_page}).",
            tender_id=state["tender_id"],
            analysis_id=state["analysis_id"],
            node=node,
        )
