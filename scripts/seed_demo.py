"""Demo data for trying the MCP servers by hand: `make seed`.

Creates one MSME (Sharma Electricals) with documents (one expired, so expiry
handling is visible) and past projects, and three tenders built from the
fixture PDFs, ingested through the real pipeline (real embedder, real OCR).
Safe to re-run: existing demo rows are left alone.

The same builders are used by the MCP tests, so what you see in Claude
Desktop is what the tests assert on. Dates are relative to "today" so the
expired / valid split stays true whenever you run it.
"""

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import Embedder
from core.storage import ObjectStore, tender_document_key
from db.models import Company, CompanyDocument, PastProject, Tender, TenderDocument
from db.models.enums import ClientType, CompanyDocType, MsmeCategory, TenderDocKind, TenderSource
from ingestion.parsing.ocr import OcrEngine
from ingestion.pipeline import ingest_document

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
DEMO_GSTIN = "07ABCDE1234F1Z5"  # synthetic, valid format


def build_demo_company(today: date) -> Company:
    company = Company(
        id=uuid.uuid4(),
        name="Sharma Electricals Pvt Ltd",
        contact_name="Rakesh Sharma",  # fictional; the dashboard greets by first name
        founded_year=2011,
        gstin=DEMO_GSTIN,
        pan="ABCDE1234F",
        udyam_no="UDYAM-DL-07-0012345",
        msme_category=MsmeCategory.SMALL,
        state="Delhi",
        annual_turnover={"2022-23": "4200000.00", "2023-24": "5600000.00", "2024-25": "6100000.00"},
        net_worth=Decimal("2300000.00"),
        sectors=["IT hardware", "electrical installation"],
        operating_states=["Delhi", "Haryana", "Uttar Pradesh"],
        keywords=["desktop", "laptop", "UPS", "networking", "installation"],
        # Digest goes here; in dev, Mailpit catches it (http://localhost:8025).
        notify_email="owner@sharma-electricals.example",
    )
    company.documents = [
        CompanyDocument(
            doc_type=CompanyDocType.GST, title="GST registration", file_key="demo/gst.pdf"
        ),
        CompanyDocument(doc_type=CompanyDocType.PAN, title="PAN card", file_key="demo/pan.pdf"),
        CompanyDocument(
            doc_type=CompanyDocType.UDYAM, title="Udyam certificate", file_key="demo/udyam.pdf"
        ),
        CompanyDocument(
            doc_type=CompanyDocType.ISO,
            title="ISO 9001:2015 certificate",
            file_key="demo/iso.pdf",
            issued_on=today - timedelta(days=3 * 365 + 30),
            valid_until=today - timedelta(days=30),  # expired: a classic rejection reason
        ),
        CompanyDocument(
            doc_type=CompanyDocType.AUDITED_FINANCIALS,
            title="Audited balance sheets FY22-FY25",
            file_key="demo/financials.pdf",
            valid_until=today + timedelta(days=200),
        ),
    ]
    company.past_projects = [
        PastProject(
            title="Supply of 80 desktop computers",
            client_name="Directorate of Education, GNCTD",
            client_type=ClientType.STATE_GOVT,
            value=Decimal("2600000.00"),
            start_date=today - timedelta(days=500),
            end_date=today - timedelta(days=420),
            completion_cert_key="demo/cc1.pdf",
        ),
        PastProject(
            title="UPS supply and installation, 40 sites",
            client_name="Northern Railway",
            client_type=ClientType.CENTRAL_GOVT,
            value=Decimal("2100000.00"),
            start_date=today - timedelta(days=300),
            end_date=today - timedelta(days=250),
            completion_cert_key="demo/cc2.pdf",
        ),
        PastProject(
            title="Office networking and CCTV",
            client_name="Private hospital chain",
            client_type=ClientType.PRIVATE,
            value=Decimal("900000.00"),
            start_date=today - timedelta(days=200),
            end_date=today - timedelta(days=150),
        ),
    ]
    return company


@dataclass
class DemoTender:
    source_ref: str
    title: str
    organization: str
    deadline_days: int
    value: Decimal | None
    files: list[tuple[str, TenderDocKind]]
    source: TenderSource = TenderSource.MANUAL


DEMO_TENDERS = [
    DemoTender(
        "DEMO-DESKTOPS-2026",
        "Supply, installation and commissioning of 120 desktop computers",
        "District Collectorate, Gurugram",
        deadline_days=20,
        value=Decimal("7500000.00"),
        files=[
            ("text_tender.pdf", TenderDocKind.MAIN),
            ("table_tender.pdf", TenderDocKind.ANNEXURE),
            ("corrigendum_1.pdf", TenderDocKind.CORRIGENDUM),
        ],
    ),
    DemoTender(
        "DEMO-WARRANTY-2026",
        "Annual maintenance and onsite warranty for IT equipment",
        "Municipal Corporation, Faridabad",
        deadline_days=10,
        value=Decimal("1800000.00"),
        files=[("scanned_tender.pdf", TenderDocKind.MAIN)],
    ),
    # A listing with no documents yet, like most GeM rows: only keyword search finds it.
    DemoTender(
        "GEM/2026/B/7654399",
        "Laptops and laser printers (Q3)",
        "Ministry of Railways / Northern Railway",
        deadline_days=15,
        value=None,
        files=[],
        source=TenderSource.GEM,
    ),
]


async def seed(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
    today: date | None = None,
) -> dict[str, uuid.UUID]:
    """Create the demo company and tenders. Returns their ids by name."""
    today = today or datetime.now(UTC).date()  # UTC, like the API
    ids: dict[str, uuid.UUID] = {}

    async with sessions() as session, session.begin():
        existing = await session.scalar(select(Company).where(Company.gstin == DEMO_GSTIN))
        if existing is None:
            existing = build_demo_company(today)
            session.add(existing)
        ids["company"] = existing.id

    to_ingest: list[uuid.UUID] = []
    for spec in DEMO_TENDERS:
        async with sessions() as session, session.begin():
            tender = await session.scalar(
                select(Tender).where(
                    Tender.source == spec.source, Tender.source_ref == spec.source_ref
                )
            )
            if tender is not None:
                ids[spec.source_ref] = tender.id
                continue
            tender = Tender(
                id=uuid.uuid4(),
                source=spec.source,
                source_ref=spec.source_ref,
                title=spec.title,
                organization=spec.organization,
                value_estimate=spec.value,
                bid_deadline=datetime.now(UTC) + timedelta(days=spec.deadline_days),
            )
            session.add(tender)
            await session.flush()
            ids[spec.source_ref] = tender.id
            for filename, kind in spec.files:
                data = (FIXTURES / filename).read_bytes()
                doc_id = uuid.uuid4()
                key = tender_document_key(tender.id, doc_id)
                await store.put(key, data)
                session.add(
                    TenderDocument(
                        id=doc_id,
                        tender_id=tender.id,
                        kind=kind,
                        filename=filename,
                        file_key=key,
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                )
                to_ingest.append(doc_id)

    for doc_id in to_ingest:
        await ingest_document(sessions, doc_id, store, embedder, ocr)
    return ids


async def _main() -> None:
    from core.config import get_settings
    from core.embeddings import get_embedder
    from core.storage import get_object_store
    from ingestion.parsing.ocr import TesseractOcr
    from mcp_servers.common.deps import default_deps

    logging.basicConfig(level=logging.INFO)
    try:
        ocr: OcrEngine | None = TesseractOcr(get_settings().ocr_languages)
    except Exception:
        logging.warning("Tesseract not available; scanned pages will be skipped")
        ocr = None
    deps = default_deps()
    ids = await seed(deps.sessions, get_object_store(), get_embedder(), ocr)
    # The matching demo: 31 labelled listings (scripts/demo_listings.py).
    from scripts.demo_listings import seed_listings

    listings = await seed_listings(deps.sessions)
    print(f"Matching demo: {len(listings)} listings (make match to run matching).")
    # A tender PDF for each, so every tender on the demo can be analysed.
    from scripts.demo_listing_pdfs import attach_listing_pdfs

    added = await attach_listing_pdfs(deps.sessions, get_object_store(), get_embedder(), ocr)
    print(f"Sample listings: {added} tender PDFs added.")
    print("\nDemo data ready. Use these ids in the MCP Inspector / Claude Desktop:")
    for name, value in ids.items():
        print(f"  {name:<22} {value}")


if __name__ == "__main__":
    asyncio.run(_main())
