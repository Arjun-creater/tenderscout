"""Synthetic tender listings for the matching demo, labelled for evaluation.

Listing-only (no PDFs), like most GeM rows. They're built so that each funnel
stage visibly removes tenders for the demo company (IT hardware + electrical
installation, Delhi / Haryana / Uttar Pradesh, average turnover ~₹53 lakh):

- other states, too large, too soon or closed: removed by the SQL filters;
- in-state but unrelated work (catering, roads, uniforms): should score low;
- IT / electrical work in its states: should score high.

`relevant` is the expected answer for the demo company: True, False, or
None for borderline ones (adjacent electrical work). Phase 7's evals use
these labels to check the funnel doesn't drop good tenders.

Every name and number is made up.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import Tender
from db.models.enums import TenderSource, TenderStatus

L = Decimal(100_000)  # one lakh
CR = Decimal(10_000_000)  # one crore


@dataclass(frozen=True)
class Listing:
    ref: str
    title: str
    organization: str
    category: str
    location: str | None
    value: Decimal | None
    days: int  # deadline in days from now (negative: passed)
    relevant: bool | None
    why: str  # what the funnel should do with it
    status: TenderStatus = TenderStatus.OPEN


LISTINGS = [
    # --- should match -------------------------------------------------------------
    Listing(
        "DEMO-L-01",
        "Supply of 50 laptops for district offices",
        "Deputy Commissioner Office, Noida",
        "IT hardware",
        "Noida, Uttar Pradesh",
        32 * L,
        14,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-02",
        "Supply of 10 kVA online UPS systems (25 units)",
        "AIIMS New Delhi",
        "Electrical equipment",
        "New Delhi, Delhi",
        18 * L,
        12,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-03",
        "Structured LAN cabling and network switches for school buildings",
        "Directorate of Education, GNCTD",
        "Networking",
        "Delhi",
        22 * L,
        18,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-04",
        "CCTV surveillance system installation at bus depots",
        "Haryana Roadways, Rohtak",
        "Security systems",
        "Rohtak, Haryana",
        40 * L,
        21,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-05",
        "Desktop computers and laser printers for tehsil offices",
        "Revenue Department, Lucknow",
        "IT hardware",
        "Lucknow, Uttar Pradesh",
        60 * L,
        16,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-06",
        "Electrical rewiring and LED light fitting, civil hospital",
        "PWD (B&R) Haryana, Hisar",
        "Electrical works",
        "Hisar, Haryana",
        35 * L,
        20,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-07",
        "Annual maintenance of computers, printers and UPS",
        "Delhi Jal Board",
        "IT services",
        "Delhi",
        12 * L,
        9,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-08",
        "Supply of rack servers and managed network switches",
        "National Informatics Centre",
        "IT hardware",
        "New Delhi, Delhi",
        90 * L,
        25,
        True,
        "match (large)",
    ),
    Listing(
        "DEMO-L-09",
        "Computers and interactive panels for smart classrooms",
        "Samagra Shiksha, Ghaziabad",
        "IT hardware",
        "Ghaziabad, Uttar Pradesh",
        75 * L,
        19,
        True,
        "match",
    ),
    Listing(
        "DEMO-L-10",
        "Laptops for polytechnic students (rate contract)",
        "Department of Technical Education, Haryana",
        "IT hardware",
        "Panchkula, Haryana",
        Decimal("1.2") * CR,
        30,
        True,
        "match (large)",
    ),
    Listing(
        "DEMO-L-11",
        "Supply of desktop computers, all-India rate contract",
        "Ministry of Education",
        "IT hardware",
        "All India",
        50 * L,
        22,
        True,
        "match (national)",
    ),
    # --- borderline: adjacent electrical work -------------------------------------
    Listing(
        "DEMO-L-12",
        "Solar street light installation in villages",
        "HAREDA, Haryana",
        "Renewable energy",
        "Karnal, Haryana",
        55 * L,
        24,
        None,
        "borderline",
    ),
    Listing(
        "DEMO-L-13",
        "Supply of 125 kVA diesel generator set",
        "Delhi Transport Corporation",
        "Electrical equipment",
        "Delhi",
        30 * L,
        15,
        None,
        "borderline",
    ),
    # --- in its states and affordable, but not its business ------------------------
    Listing(
        "DEMO-L-14",
        "Construction of boundary wall at government school",
        "PWD Delhi",
        "Civil works",
        "Delhi",
        45 * L,
        17,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-15",
        "Supply of hospital beds and mattresses",
        "CMO Meerut",
        "Medical furniture",
        "Meerut, Uttar Pradesh",
        28 * L,
        13,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-16",
        "Catering services for university hostel",
        "University of Delhi",
        "Catering",
        "Delhi",
        15 * L,
        11,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-17",
        "Sanitation and housekeeping services",
        "Municipal Corporation Gurugram",
        "Housekeeping",
        "Gurugram, Haryana",
        50 * L,
        14,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-18",
        "Supply of office furniture for district court",
        "District Court, Faridabad",
        "Furniture",
        "Faridabad, Haryana",
        20 * L,
        10,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-19",
        "Printing of answer booklets",
        "UP Board, Prayagraj",
        "Printing",
        "Prayagraj, Uttar Pradesh",
        30 * L,
        12,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-20",
        "Road resurfacing and electrical pole shifting",
        "Noida Authority",
        "Civil works",
        "Noida, Uttar Pradesh",
        Decimal("1.8") * CR,
        28,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-21",
        "Supply of medicines and surgical consumables",
        "ESIC Hospital, Delhi",
        "Pharmaceuticals",
        "Delhi",
        65 * L,
        20,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-22",
        "Security guard services for depots",
        "Delhi Transport Corporation",
        "Manpower",
        "Delhi",
        80 * L,
        18,
        False,
        "low score",
    ),
    Listing(
        "DEMO-L-23",
        "Uniforms and shoes for police staff",
        "Haryana Police, Karnal",
        "Textiles",
        "Karnal, Haryana",
        25 * L,
        16,
        False,
        "low score",
    ),
    # --- removed by the SQL filters, before any embedding or LLM -------------------
    Listing(
        "DEMO-L-24",
        "Laptops for government schools",
        "Samagra Shiksha Kerala",
        "IT hardware",
        "Thiruvananthapuram, Kerala",
        40 * L,
        20,
        False,
        "filter: state",
    ),
    Listing(
        "DEMO-L-25",
        "Online UPS systems for bank branches",
        "State Bank Circle Office, Chennai",
        "Electrical equipment",
        "Chennai, Tamil Nadu",
        20 * L,
        15,
        False,
        "filter: state",
    ),
    Listing(
        "DEMO-L-26",
        "LAN networking for regional offices",
        "MSEDCL, Mumbai",
        "Networking",
        "Mumbai, Maharashtra",
        35 * L,
        18,
        False,
        "filter: state",
    ),
    Listing(
        "DEMO-L-27",
        "CCTV for metro stations",
        "Kolkata Metro Rail",
        "Security systems",
        "Kolkata, West Bengal",
        30 * L,
        21,
        False,
        "filter: state",
    ),
    Listing(
        "DEMO-L-28",
        "Tier-III data centre build-out",
        "Delhi e-Governance Society",
        "IT infrastructure",
        "New Delhi, Delhi",
        25 * CR,
        40,
        False,
        "filter: value",
    ),
    Listing(
        "DEMO-L-29",
        "Statewide IT hardware rate contract",
        "UP Electronics Corporation",
        "IT hardware",
        "Lucknow, Uttar Pradesh",
        12 * CR,
        35,
        False,
        "filter: value",
    ),
    Listing(
        "DEMO-L-30",
        "Supply of laser printers",
        "Delhi Police HQ",
        "IT hardware",
        "Delhi",
        8 * L,
        1,
        False,
        "filter: deadline too soon",
    ),
    Listing(
        "DEMO-L-31",
        "Desktop computers for record room",
        "Collectorate, Gurugram",
        "IT hardware",
        "Gurugram, Haryana",
        10 * L,
        5,
        False,
        "filter: closed",
        status=TenderStatus.CLOSED,
    ),
]


async def seed_listings(sessions: async_sessionmaker[AsyncSession]) -> dict[str, uuid.UUID]:
    """Insert the listings (idempotent on source + ref). Returns ids by ref."""
    ids: dict[str, uuid.UUID] = {}
    now = datetime.now(UTC)
    async with sessions() as session, session.begin():
        existing = {
            t.source_ref: t.id
            for t in await session.scalars(
                select(Tender).where(
                    Tender.source == TenderSource.MANUAL,
                    Tender.source_ref.in_([x.ref for x in LISTINGS]),
                )
            )
        }
        for x in LISTINGS:
            if x.ref in existing:
                ids[x.ref] = existing[x.ref]
                continue
            t = Tender(
                id=uuid.uuid4(),
                source=TenderSource.MANUAL,
                source_ref=x.ref,
                title=x.title,
                organization=x.organization,
                category=x.category,
                location=x.location,
                value_estimate=x.value,
                bid_deadline=now + timedelta(days=x.days),
                status=x.status,
                raw_meta={"demo": True, "expected": x.why},
            )
            session.add(t)
            ids[x.ref] = t.id
    return ids
