"""tender-mcp tools through a real MCP client (in-memory transport)."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import Tender
from mcp_servers.tender_mcp.server import merge_overlapping
from tests.conftest import McpTestClient, call_error, call_ok

pytestmark = pytest.mark.db

DESKTOPS = "DEMO-DESKTOPS-2026"
WARRANTY = "DEMO-WARRANTY-2026"
GEM_LISTING = "GEM/2026/B/7654399"


# --- search_tenders -------------------------------------------------------------


async def test_search_without_query_lists_open_tenders_by_deadline(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "search_tenders", {})
    refs = [t["source_ref"] for t in out["tenders"]]
    assert refs == [WARRANTY, GEM_LISTING, DESKTOPS]  # deadlines +10, +15, +20 days
    assert all(t["score"] is None for t in out["tenders"])


async def test_semantic_search_finds_tender_by_its_pdf_content(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(
        tender_client, "search_tenders", {"query": "earnest money deposit exemption"}
    )
    top = out["tenders"][0]
    assert top["source_ref"] == DESKTOPS
    assert "semantic" in top["matched_via"]
    assert 0 < top["score"] <= 1


async def test_keyword_search_finds_listing_without_documents(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "search_tenders", {"query": "laser printers"})
    top = out["tenders"][0]
    # Ranked first, not buried under weakly related semantic hits (RRF).
    assert top["source_ref"] == GEM_LISTING
    assert top["matched_via"] == ["keyword"]
    assert top["score"] is None
    assert top["document_count"] == 0


async def test_search_filters(tender_client: McpTestClient, demo: dict[str, uuid.UUID]) -> None:
    gem_only = await call_ok(tender_client, "search_tenders", {"source": "gem"})
    assert [t["source_ref"] for t in gem_only["tenders"]] == [GEM_LISTING]

    big = await call_ok(tender_client, "search_tenders", {"min_value": "5000000"})
    assert [t["source_ref"] for t in big["tenders"]] == [DESKTOPS]
    assert big["tenders"][0]["value_estimate"] == "7500000.00"  # money as a string

    closed = await call_ok(tender_client, "search_tenders", {"status": "closed"})
    assert closed["tenders"] == []


async def test_search_and_screening_never_show_a_private_upload(
    tender_client: McpTestClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    # The server doesn't know who is asking, so a company's upload is never listed.
    async with sessions() as s, s.begin():
        tender = await s.get_one(Tender, demo[WARRANTY])
        tender.owner_company_id = demo["company"]

    listed = await call_ok(tender_client, "search_tenders", {})
    assert [t["source_ref"] for t in listed["tenders"]] == [GEM_LISTING, DESKTOPS]
    found = await call_ok(tender_client, "search_tenders", {"query": "onsite warranty"})
    assert WARRANTY not in [t["source_ref"] for t in found["tenders"]]
    # The bid graph still reads it by id, once the API has checked ownership.
    detail = await call_ok(tender_client, "get_tender", {"tender_id": str(demo[WARRANTY])})
    assert detail["source_ref"] == WARRANTY


async def test_search_rejects_limit_over_50(tender_client: McpTestClient) -> None:
    assert "limit" in await call_error(tender_client, "search_tenders", {"limit": 500})


# --- get_tender -----------------------------------------------------------------


async def test_get_tender_lists_documents_and_corrigenda(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "get_tender", {"tender_id": str(demo[DESKTOPS])})

    assert out["title"].startswith("Supply, installation")
    assert out["corrigendum_count"] == 1
    assert 19 <= out["days_to_deadline"] <= 20
    kinds = {d["filename"]: (d["kind"], d["parse_status"]) for d in out["documents"]}
    assert kinds == {
        "text_tender.pdf": ("main", "parsed"),
        "table_tender.pdf": ("annexure", "parsed"),
        "corrigendum_1.pdf": ("corrigendum", "parsed"),
    }
    assert all(d["chunk_count"] > 0 for d in out["documents"])


async def test_get_tender_reports_ocr_pages(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "get_tender", {"tender_id": str(demo[WARRANTY])})
    assert out["documents"][0]["ocr_page_count"] == 1


async def test_unknown_tender_is_a_readable_tool_error(tender_client: McpTestClient) -> None:
    message = await call_error(tender_client, "get_tender", {"tender_id": str(uuid.uuid4())})
    assert "No tender with id" in message
    assert "search_tenders" in message  # tells the LLM how to recover


async def test_malformed_id_is_rejected_by_schema(tender_client: McpTestClient) -> None:
    assert "tender_id" in await call_error(tender_client, "get_tender", {"tender_id": "abc"})


# --- get_tender_chunks ----------------------------------------------------------


async def test_chunks_by_query_are_ranked_and_cited(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(
        tender_client,
        "get_tender_chunks",
        {
            "tender_id": str(demo[DESKTOPS]),
            "query": "minimum average annual turnover",
            "top_k": 3,
        },
    )
    chunks = out["chunks"]
    assert 1 <= len(chunks) <= 3
    assert "turnover" in chunks[0]["text"].lower()
    scores = [c["score"] for c in chunks]
    assert scores == sorted(scores, reverse=True)
    for c in chunks:
        assert 1 <= c["page_start"] <= c["page_end"]
        assert c["filename"].endswith(".pdf")


async def test_chunks_can_be_restricted_to_tables(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(
        tender_client,
        "get_tender_chunks",
        {"tender_id": str(demo[DESKTOPS]), "query": "turnover", "kinds": ["table"]},
    )
    assert out["chunks"] and all(c["kind"] == "table" for c in out["chunks"])
    assert out["chunks"][0]["text"].startswith("|S.No|Criterion|Requirement|")


async def test_chunks_by_page_for_quote_verification(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(
        tender_client,
        "get_tender_chunks",
        {"tender_id": str(demo[DESKTOPS]), "pages": [2], "document_kinds": ["main"]},
    )
    assert out["chunks"]
    for c in out["chunks"]:
        assert c["page_start"] <= 2 <= c["page_end"]
        assert c["document_kind"] == "main"
        assert c["score"] is None  # no query: reading order, no score


async def test_whole_document_reads_are_refused(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    message = await call_error(
        tender_client, "get_tender_chunks", {"tender_id": str(demo[DESKTOPS])}
    )
    assert "query" in message and "pages" in message


async def test_top_k_is_capped_at_20(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    message = await call_error(
        tender_client,
        "get_tender_chunks",
        {"tender_id": str(demo[DESKTOPS]), "query": "x", "top_k": 100},
    )
    assert "top_k" in message


# --- get_corrigenda -------------------------------------------------------------


async def test_corrigenda_return_full_text(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "get_corrigenda", {"tender_id": str(demo[DESKTOPS])})
    [corr] = out["corrigenda"]
    assert corr["filename"] == "corrigendum_1.pdf"
    assert "15 January 2027" in corr["text"]
    assert "Rs. 40 Lakhs" in corr["text"]
    assert corr["truncated"] is False


async def test_tender_without_corrigenda(
    tender_client: McpTestClient, demo: dict[str, uuid.UUID]
) -> None:
    out = await call_ok(tender_client, "get_corrigenda", {"tender_id": str(demo[WARRANTY])})
    assert out["corrigenda"] == []


def test_merge_overlapping_drops_repeated_paragraphs_and_sentence_tails() -> None:
    chunks = [
        "Para A.\n\nPara B. Second sentence.",
        "Second sentence.\n\nPara C.",  # sentence-tail overlap
        "Para C.\n\nPara D.",  # whole-paragraph overlap
    ]
    assert merge_overlapping(chunks) == (
        "Para A.\n\nPara B. Second sentence.\n\nPara C.\n\nPara D."
    )
