"""A tender PDF for each sample listing that has none, so every tender on the
demo site can be analysed.

The matching demo's listings (scripts/demo_listings.py) are listing-only, like
most GeM rows. That is right for testing matching, but on a public demo a
visitor would see "PDF not available" on almost every tender. This writes a
short, ordinary-looking notice inviting tenders for each one, from the
listing's own title, buyer, value and deadline, and ingests it through the
real pipeline (stored, parsed, chunked, embedded) like an uploaded PDF.

The eligibility criteria scale with the tender's value (turnover 30%, one
similar work 40%), so the demo company qualifies for small IT and electrical
work and falls short on the big ones: the analyses come out varied. Every
name and number is made up.

    python -m scripts.demo_listing_pdfs     (also run by make seed / make live-seed)
"""

import asyncio
import hashlib
import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import Embedder
from core.storage import ObjectStore, tender_document_key
from db.models import Tender, TenderDocument
from db.models.enums import TenderDocKind, TenderSource, TenderStatus
from evals.render import render_pages
from evals.schema import Block, Page
from ingestion.parsing.ocr import OcrEngine
from ingestion.pipeline import ingest_document
from scripts.demo_listings import LISTINGS

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
L = Decimal(100_000)
DEFAULT_VALUE = 25 * L  # for a listing that states no value
# The demo seed's listing-only GeM row (scripts/seed_demo.py) gets one too.
EXTRA_REFS = ("GEM/2026/B/7654399",)
GOODS = ("hardware", "equipment", "electrical", "networking", "furniture", "medical", "supply")


def rupees(amount: Decimal) -> str:
    """Rs. 64,000 / Rs. 12.50 lakh / Rs. 1.20 crore, the way tender notices write amounts."""
    if amount < L:
        return f"Rs. {int(amount.quantize(Decimal('1'), ROUND_HALF_UP)):,}"
    if amount >= 100 * L:
        return f"Rs. {(amount / (100 * L)).quantize(Decimal('0.01'), ROUND_HALF_UP)} crore"
    return f"Rs. {(amount / L).quantize(Decimal('0.01'), ROUND_HALF_UP)} lakh"


def notice_pages(tender: Tender) -> list[Page]:
    """The notice's pages, from the listing's fields."""
    value = tender.value_estimate or DEFAULT_VALUE
    is_goods = any(w in (tender.category or tender.title).lower() for w in GOODS)
    due = tender.bid_deadline.astimezone(IST) if tender.bid_deadline else None
    due_text = due.strftime("%d-%m-%Y, 15:00 hrs") if due else "as published on the portal"
    emd = value * Decimal("0.02")
    org = tender.organization or "The Buyer"
    criteria = [
        ["S.No.", "Eligibility criterion", "Document to submit"],
        [
            "1",
            "Average annual turnover of the bidder in the last three financial years "
            f"(2022-23, 2023-24, 2024-25) shall be at least {rupees(value * Decimal('0.3'))}.",
            "Audited balance sheets or CA certificate",
        ],
        [
            "2",
            "The bidder shall have successfully completed at least one similar work of value "
            f"not less than {rupees(value * Decimal('0.4'))} for a Government department or "
            "PSU during the last five years.",
            "Work order and completion certificate",
        ],
        ["3", "Valid GST registration and PAN of the bidder.", "GST certificate, PAN card"],
    ]
    if is_goods:
        criteria.append(
            [
                "4",
                "The bidder shall hold a valid ISO 9001 quality management certificate.",
                "ISO 9001 certificate",
            ]
        )
    terms = [
        (
            "Delivery / completion",
            "within 60 days of the purchase order"
            if is_goods
            else "the contract runs for 12 months from the date of award",
        ),
        ("Payment", "within 30 days of acceptance, against a correct invoice"),
        (
            "Warranty",
            "3 years comprehensive onsite warranty from the date of installation"
            if is_goods
            else "not applicable",
        ),
        (
            "Liquidated damages",
            "0.5% of the order value per week of delay, up to a maximum of 10%",
        ),
        ("Performance security", "5% of the order value, valid until 60 days after completion"),
    ]
    return [
        Page(
            blocks=[
                Block(type="heading", text="NOTICE INVITING TENDER"),
                Block(
                    type="para",
                    text=f"{org} invites online bids from eligible bidders for: {tender.title}.",
                ),
                Block(
                    type="table",
                    widths=[170, 330],
                    rows=[
                        ["Tender reference", tender.source_ref],
                        ["Location", tender.location or "As per scope of work"],
                        ["Estimated cost", rupees(value)],
                        [
                            "Earnest money deposit (EMD)",
                            f"{rupees(emd)}. Micro and small enterprises registered on Udyam "
                            "are exempt from EMD.",
                        ],
                        ["Last date for bid submission", due_text],
                    ],
                ),
                Block(type="heading", text="1. Eligibility criteria"),
                Block(type="table", widths=[40, 300, 160], rows=criteria),
                Block(
                    type="para",
                    text="Bids not meeting every eligibility criterion above shall be rejected "
                    "without further evaluation.",
                ),
            ]
        ),
        Page(
            blocks=[
                Block(type="heading", text="2. Scope of work"),
                Block(
                    type="para",
                    text=f"{tender.title}, at the locations of {org}, as per the specifications "
                    "and quantities in the schedule of requirements. Rates shall include supply, "
                    "transport, installation, testing and handing over where applicable.",
                ),
                Block(type="heading", text="3. Terms and conditions"),
                Block(type="table", widths=[170, 330], rows=[[k, v] for k, v in terms]),
                Block(
                    type="para",
                    text="The bid shall remain valid for 90 days from the last date of bid "
                    "submission. The buyer reserves the right to accept or reject any bid "
                    "without assigning any reason.",
                ),
            ]
        ),
    ]


def notice_pdf(tender: Tender) -> bytes:
    header = f"{tender.source_ref} | {tender.organization or ''} | {tender.title}"[:110]
    return render_pages(header, notice_pages(tender), seed=tender.source_ref)


async def attach_listing_pdfs(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
) -> int:
    """A notice PDF for each open sample listing without one, ingested. Idempotent:
    returns how many it added (0 on a second run)."""
    refs = [x.ref for x in LISTINGS] + list(EXTRA_REFS)
    has_document = exists().where(TenderDocument.tender_id == Tender.id)
    to_ingest: list[uuid.UUID] = []
    async with sessions() as session, session.begin():
        tenders = list(
            await session.scalars(
                select(Tender).where(
                    Tender.source.in_([TenderSource.MANUAL, TenderSource.GEM]),
                    Tender.source_ref.in_(refs),
                    Tender.owner_company_id.is_(None),
                    Tender.status == TenderStatus.OPEN,
                    ~has_document,
                )
            )
        )
        for tender in tenders:
            data = notice_pdf(tender)
            doc_id = uuid.uuid4()
            key = tender_document_key(tender.id, doc_id)
            await store.put(key, data)
            session.add(
                TenderDocument(
                    id=doc_id,
                    tender_id=tender.id,
                    kind=TenderDocKind.MAIN,
                    filename=f"{tender.source_ref.replace('/', '-')}-notice.pdf",
                    file_key=key,
                    sha256=hashlib.sha256(data).hexdigest(),
                )
            )
            to_ingest.append(doc_id)
    for doc_id in to_ingest:
        await ingest_document(sessions, doc_id, store, embedder, ocr)
    return len(to_ingest)


async def _main() -> None:
    from core.embeddings import get_embedder
    from core.storage import get_object_store
    from mcp_servers.common.deps import default_deps

    logging.basicConfig(level=logging.INFO)
    added = await attach_listing_pdfs(
        default_deps().sessions, get_object_store(), get_embedder(), None
    )
    print(f"Sample listings: {added} tender PDFs added.")


if __name__ == "__main__":
    asyncio.run(_main())
