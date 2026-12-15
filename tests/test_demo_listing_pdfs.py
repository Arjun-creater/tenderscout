"""Every sample listing on the demo gets a tender PDF it can be analysed from
(scripts/demo_listing_pdfs.py)."""

from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import FakeEmbedder
from core.storage import InMemoryObjectStore
from db.models import Tender, TenderDocument
from db.models.enums import ParseStatus, TenderStatus
from scripts.demo_listing_pdfs import attach_listing_pdfs, notice_pdf, rupees
from scripts.demo_listings import LISTINGS, seed_listings


def test_amounts_read_like_a_tender_notice() -> None:
    assert rupees(Decimal(64_000)) == "Rs. 64,000"
    assert rupees(Decimal(960_000)) == "Rs. 9.60 lakh"
    assert rupees(Decimal(12_000_000)) == "Rs. 1.20 crore"


def test_notice_states_the_listing_and_criteria_scaled_to_its_value() -> None:
    t = Tender(
        source_ref="DEMO-L-99", title="Supply of 50 laptops", organization="DC Office, Noida",
        category="IT hardware", location="Noida", value_estimate=Decimal(3_200_000),
    )  # fmt: skip
    with pymupdf.open(stream=notice_pdf(t), filetype="pdf") as doc:  # type: ignore[no-untyped-call]
        text = " ".join(" ".join(doc[i].get_text() for i in range(doc.page_count)).split())
    for expected in ["DEMO-L-99", "Supply of 50 laptops", "Rs. 32.00 lakh", "Rs. 9.60 lakh",
                     "Rs. 12.80 lakh", "ISO 9001", "Rs. 64,000"]:  # fmt: skip
        assert expected in text, expected


@pytest.mark.db
async def test_every_open_listing_gets_a_parsed_pdf_once(
    sessions: async_sessionmaker[AsyncSession], store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    ids = await seed_listings(sessions)
    added = await attach_listing_pdfs(sessions, store, embedder, None)

    open_refs = {x.ref for x in LISTINGS if x.status == TenderStatus.OPEN}
    assert added == len(open_refs)
    async with sessions() as s:
        rows = (
            await s.execute(
                select(Tender.source_ref, TenderDocument.parse_status)
                .join(TenderDocument, TenderDocument.tender_id == Tender.id)
                .where(Tender.id.in_(list(ids.values())))
            )
        ).all()
    assert {ref for ref, _ in rows} == open_refs
    assert {status for _, status in rows} == {ParseStatus.PARSED}
    assert len(store.objects) == added

    assert await attach_listing_pdfs(sessions, store, embedder, None) == 0  # idempotent
    async with sessions() as s:
        docs = await s.scalar(
            select(func.count()).where(TenderDocument.tender_id.in_(list(ids.values())))
        )
    assert docs == added
