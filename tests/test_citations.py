"""Citation validator: pure matching rules, then against the ingested demo tender."""

import uuid

import pytest

from agents.citations import CitationValidator, normalize, page_slice, quote_in_text
from agents.state import Cited
from agents.tools import McpTools
from db.models.enums import TenderDocKind
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.schemas import TenderDetail
from mcp_servers.tender_mcp.server import create_server as tender_server

# --- pure functions ---------------------------------------------------------------


def test_normalize_absorbs_layout_and_typography() -> None:
    assert (
        normalize("Bidder\u2019s  \u201cvalid\u201d\nISO\u00a09001") == 'bidder\'s "valid" iso 9001'
    )
    assert normalize("half-\nyearly") == normalize("half - yearly") == normalize("halfyearly")
    assert normalize("| 1 | Average annual turnover | Rs. 2 Crore |") == (
        "1 average annual turnover rs. 2 crore"
    )
    assert normalize("[page 3]\nText") == "text"
    # A wrapped table cell, as PyMuPDF's to_markdown() writes it.
    assert normalize("|minimum INR<br>1.00 Crore|") == normalize("minimum INR 1.00 Crore")


def test_page_slice_of_multi_page_chunk() -> None:
    text = "[page 2]\nTurnover clause.\n\n[page 3]\nEMD clause."
    assert page_slice(text, 2, 3, 2).strip() == "Turnover clause."
    assert page_slice(text, 2, 3, 3).strip() == "EMD clause."
    assert page_slice(text, 2, 3, 4) == ""
    assert page_slice("single page", 5, 5, 5) == "single page"
    assert page_slice("single page", 5, 5, 6) == ""


@pytest.mark.parametrize(
    ("quote", "ok"),
    [
        ("The bidder must hold a valid ISO 9001 certificate", True),
        ("the  BIDDER must hold a valid\nISO 9001 certificate", True),  # case/whitespace
        ("The bidder must hold ... ISO 9001 certificate", True),  # ellipsis, in order
        ("ISO 9001 certificate ... The bidder must hold", False),  # ellipsis, wrong order
        ("The bidder must hold a valid ISO 14001 certificate", False),  # near miss
        ("The bidder must possess a valid ISO 9001 certificate", False),  # paraphrase
        ("ISO 9001", False),  # too short to prove anything
        ("", False),
    ],
)
def test_quote_in_text(quote: str, ok: bool) -> None:
    page = "2.3 The bidder must hold a valid ISO 9001 certificate and a valid GST registration."
    assert quote_in_text(quote, page) is ok


# --- against the demo tender (real ingestion, MCP in memory) ------------------------


def cited(doc: uuid.UUID | None, page: int, quote: str) -> Cited:
    return Cited(source_document_id=doc, source_page=page, source_quote=quote)


@pytest.fixture
async def desktops(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps
) -> tuple[McpTools, TenderDetail]:
    tools = McpTools(tender_server(mcp_deps), company_server(mcp_deps))
    return tools, await tools.get_tender(demo["DEMO-DESKTOPS-2026"], node="test")


def doc_id(tender: TenderDetail, kind: TenderDocKind) -> uuid.UUID:
    return next(d.document_id for d in tender.documents if d.kind == kind)


@pytest.mark.db
async def test_validator_on_demo_tender(desktops: tuple[McpTools, TenderDetail]) -> None:
    tools, tender = desktops
    main = doc_id(tender, TenderDocKind.MAIN)
    annexure = doc_id(tender, TenderDocKind.ANNEXURE)
    corrigendum = doc_id(tender, TenderDocKind.CORRIGENDUM)
    turnover_50 = (
        "Minimum average annual turnover of the bidder during the last three financial "
        "years shall be Rs. 50 Lakhs"
    )
    turnover_40 = turnover_50.replace("50", "40")

    items = [
        cited(main, 2, turnover_50),  # 0 real quote, right page
        cited(main, 3, turnover_50),  # 1 real quote, wrong page
        cited(main, 2, turnover_40),  # 2 the corrigendum's words, cited on the main tender
        cited(corrigendum, 1, turnover_40),  # 3 ...and on the corrigendum: right
        cited(corrigendum, 1, "The bid end date is extended to 15 January 2027"),  # 4 page 1 of
        cited(main, 1, "The bid end date is extended to 15 January 2027"),  # 5 ...a different doc
        cited(annexure, 1, "Rs. 2 Crore (last 3 financial years)"),  # 6 Markdown table cell
        cited(main, 4, "Liquidated damages at 0.5% of the order value per week of delay"),  # 7
        cited(None, 2, turnover_50),  # 8 unknown document (bad chunk ref)
        cited(main, 2, "Bidder must have a turnover of Rs. 10 Crore in each of the last 5 years"),
    ]
    checked = await CitationValidator(tools, tender.tender_id, node="test").verify_all(items)
    assert [c.citation_verified for c in checked] == [
        True, False, False, True, True, False, True, True, False, False,
    ]  # fmt: skip
    # Copies are returned; inputs are untouched.
    assert all(i.citation_verified is None for i in items)
