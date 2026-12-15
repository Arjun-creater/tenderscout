"""Phase 7a: the API routes the web app uses. Real test DB, in-memory file
store, fake queue. No LLM, no network."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.match_runner import MatchSettings, run_matching
from apps.api.main import create_app
from core.config import get_settings
from core.embeddings import FakeEmbedder
from core.storage import InMemoryObjectStore, get_object_store
from core.tasks import FakeTaskQueue, get_task_queue
from db.models import Analysis, AuditLog, Company, DocumentFlag, Tender
from db.models.enums import AnalysisStatus, CompanyDocType, Recommendation, TenderSource
from db.session import get_session, get_sessions
from ingestion.listing import ensure_listing_embeddings
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as company_server
from mcp_servers.tender_mcp.server import create_server as tender_server
from scripts.demo_listings import seed_listings
from tests.api_auth import log_in_as_demo
from tests.match_fakes import match_llm

pytestmark = pytest.mark.db

PDF = b"%PDF-1.4\n% tiny test file\n"


@pytest.fixture
async def api(
    sessions: async_sessionmaker[AsyncSession], store: InMemoryObjectStore
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    log_in_as_demo(app, sessions)

    async def session() -> AsyncIterator[AsyncSession]:
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_sessions] = lambda: sessions
    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_task_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_store] = lambda: store
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def company_url(demo: dict[str, uuid.UUID], path: str = "") -> str:
    return f"/companies/{demo['company']}{path}"


# --- profile ---------------------------------------------------------------------------


@pytest.fixture
def digest_channels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The site can send digests: a mail server and a Telegram bot are configured."""
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    monkeypatch.setattr(get_settings(), "telegram_bot_token", SecretStr("123:test"))


async def test_no_digest_offered_where_the_site_cant_send_one(
    api: AsyncClient, demo: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "smtp_host", None)
    monkeypatch.setattr(get_settings(), "telegram_bot_token", None)
    p = (await api.get(company_url(demo))).json()
    # The demo company has a digest email, but nothing could deliver to it.
    assert p["notify_email"]
    assert p["digest"] == {"channels": [], "available": [], "time": "13:15 IST"}


async def test_profile(api: AsyncClient, demo: dict[str, uuid.UUID], digest_channels: None) -> None:
    listed = (await api.get("/companies")).json()
    assert [c["name"] for c in listed] == ["Sharma Electricals Pvt Ltd"]

    p = (await api.get(company_url(demo))).json()
    assert [y["financial_year"] for y in p["annual_turnover"]] == ["2024-25", "2023-24", "2022-23"]
    assert Decimal(p["average_turnover_last_3_fy"]) == Decimal("5300000.00")
    # No range set: matching caps at 5x average turnover.
    assert Decimal(p["effective_max_tender_value"]) == Decimal("26500000.00")
    assert p["digest"] == {
        "channels": ["email"],
        "available": ["telegram", "email"],
        "time": "13:15 IST",
    }
    assert p["contact_name"] == "Rakesh Sharma" and p["founded_year"] == 2011
    # The demo profile is complete (its expired ISO certificate isn't flagged yet).
    assert p["completeness"] == {"percent": 100, "missing": [], "missing_documents": 0}
    cleared = (await api.patch(company_url(demo), json={"founded_year": None})).json()
    c = cleared["completeness"]
    assert 0 < c["percent"] < 100 and c["missing"] == ["year founded"]
    assert (await api.get(f"/companies/{uuid.uuid4()}")).status_code == 404


async def test_edit_preferences(
    api: AsyncClient, demo: dict[str, uuid.UUID], digest_channels: None
) -> None:
    r = await api.patch(
        company_url(demo),
        json={
            "contact_name": "Rohit",
            "founded_year": 2014,
            "sectors": ["CCTV", "cctv ", "Networking"],
            "min_tender_value": "2000000",
            "max_tender_value": "30000000",
            "telegram_chat_id": "-100123",
        },
    )
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["contact_name"] == "Rohit" and p["sectors"] == ["CCTV", "Networking"]
    assert Decimal(p["effective_max_tender_value"]) == Decimal("30000000")
    assert p["digest"]["channels"] == ["telegram", "email"]
    assert p["state"] == "Delhi"  # untouched

    # The range is checked against what is stored, too.
    assert (
        await api.patch(company_url(demo), json={"min_tender_value": "40000000"})
    ).status_code == 422
    assert (await api.patch(company_url(demo), json={"gstin": "X"})).status_code == 422
    assert (await api.patch(company_url(demo), json={"notify_email": "nope"})).status_code == 422
    assert (await api.patch(company_url(demo), json={"telegram_chat_id": "abc"})).status_code == 422


async def test_edit_business_details_is_validated_and_audited(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    r = await api.patch(
        company_url(demo),
        json={
            "gstin": "07fghij5678k1z2",  # upper-cased
            "pan": "FGHIJ5678K",
            "udyam_no": "UDYAM-DL-07-0099999",
            "msme_category": "micro",
            "state": "Haryana",
            "net_worth": "4500000",
            "annual_turnover": [
                {"financial_year": "2025-26", "turnover": "7000000"},
                {"financial_year": "2024-25", "turnover": "6100000"},
                {"financial_year": "2023-24", "turnover": "5600000"},
            ],
        },
    )
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["gstin"] == "07FGHIJ5678K1Z2" and p["msme_category"] == "micro"
    assert [y["financial_year"] for y in p["annual_turnover"]] == ["2025-26", "2024-25", "2023-24"]
    # The average the checkers use moves with the new years (61+56+70)/3 lakh.
    assert Decimal(p["average_turnover_last_3_fy"]).quantize(Decimal(1)) == Decimal("6233333")

    async with sessions() as s:
        audit = await s.scalar(
            select(AuditLog).where(AuditLog.tool == "profile.update").order_by(AuditLog.id.desc())
        )
    assert audit is not None
    changes = audit.input["changes"]
    assert audit.input["company_id"] == str(demo["company"])
    # Identity numbers are masked in the log; the values are on the company row.
    assert changes["gstin"]["to"] == "07F••••••Z2" and "FGHIJ5678K" not in str(changes)
    assert changes["net_worth"]["to"] == "4500000"
    assert changes["state"] == {"from": "Delhi", "to": "Haryana"}

    feed = (await api.get(company_url(demo, "/activity"))).json()
    edit = next(i for i in feed if i["kind"] == "profile")
    assert "turnover" in edit["detail"] and "GSTIN" in edit["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"gstin": "07FGHIJ5678K1Z"},  # 14 characters
        {"pan": "FGHI5678K"},
        {"udyam_no": "UDYAM-DL-7-99999"},
        {"msme_category": "large"},
        {"state": "Atlantis"},
        {"annual_turnover": [{"financial_year": "2024-26", "turnover": "1"}]},
        {"annual_turnover": [{"financial_year": "2024-25", "turnover": "-1"}]},
        {
            "annual_turnover": [
                {"financial_year": "2024-25", "turnover": "1"},
                {"financial_year": "2024-25", "turnover": "2"},
            ]
        },
    ],
)
async def test_business_details_validation(
    api: AsyncClient, demo: dict[str, uuid.UUID], body: dict[str, object]
) -> None:
    assert (await api.patch(company_url(demo), json=body)).status_code == 422


async def test_pan_must_match_the_gstin_and_gstins_are_unique(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    # The stored GSTIN embeds ABCDE1234F: a different PAN alone is refused.
    r = await api.patch(company_url(demo), json={"pan": "ZZZZZ9999Z"})
    assert r.status_code == 422 and "doesn't match the GSTIN" in r.text

    async with sessions() as s:
        s.add(Company(name="Other Co", gstin="27KLMNO1234P1Z9"))
        await s.commit()
    taken = await api.patch(
        company_url(demo), json={"gstin": "27KLMNO1234P1Z9", "pan": "KLMNO1234P"}
    )
    assert taken.status_code == 409 and "already registered" in taken.json()["detail"]


async def test_clearing_turnover_and_identity(api: AsyncClient, demo: dict[str, uuid.UUID]) -> None:
    r = await api.patch(company_url(demo), json={"annual_turnover": [], "udyam_no": ""})
    p = r.json()
    assert p["annual_turnover"] == [] and p["average_turnover_last_3_fy"] is None
    assert p["udyam_no"] is None


# --- documents and projects ------------------------------------------------------------


async def test_documents_upload_replace_and_flags(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as s:
        s.add(DocumentFlag(company_id=demo["company"], doc_type=CompanyDocType.OEM_AUTHORIZATION,
                           reason="Tender asks for an OEM letter."))  # fmt: skip
        await s.commit()

    docs = (await api.get(company_url(demo, "/documents"))).json()
    by_type = {d["doc_type"]: d for d in docs["documents"]}
    assert by_type["iso"]["status"] == "expired" and by_type["iso"]["days_left"] == -30
    assert by_type["audited_financials"]["status"] == "valid"
    assert by_type["gst"]["status"] == "no_expiry"
    assert [m["doc_type"] for m in docs["missing"]] == ["oem_authorization"]

    later = (date.today() + timedelta(days=365)).isoformat()
    r = await api.post(
        company_url(demo, "/documents"),
        files={"file": ("oem.pdf", PDF, "application/pdf")},
        data={"doc_type": "oem_authorization", "title": "OEM letter", "issued_by": "Hikvision",
              "valid_until": later},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    oem = r.json()
    assert oem["status"] == "valid" and oem["issued_by"] == "Hikvision"
    assert (await api.get(company_url(demo, "/documents"))).json()["missing"] == []  # resolved

    f = await api.get(company_url(demo, f"/documents/{oem['id']}/file"))
    assert f.status_code == 200 and f.content == PDF
    assert f.headers["content-type"] == "application/pdf"

    # Replace the expired ISO certificate with a renewed one: same row, new dates.
    iso_id = by_type["iso"]["id"]
    r = await api.post(
        company_url(demo, "/documents"),
        files={"file": ("iso.pdf", PDF, "application/pdf")},
        data={"doc_type": "iso", "title": "ISO 9001:2015", "valid_until": later,
              "replaces": iso_id},
    )  # fmt: skip
    assert r.status_code == 201 and r.json()["id"] == iso_id and r.json()["status"] == "valid"

    bad = await api.post(
        company_url(demo, "/documents"),
        files={"file": ("x.exe", b"MZ...", "application/octet-stream")},
        data={"doc_type": "other", "title": "x"},
    )
    assert bad.status_code == 415
    fake_pdf = await api.post(
        company_url(demo, "/documents"),
        files={"file": ("x.pdf", b"not a pdf", "application/pdf")},
        data={"doc_type": "other", "title": "x"},
    )
    assert fake_pdf.status_code == 415
    # Seeded documents have no stored file: 404, not a crash.
    gst = by_type["gst"]["id"]
    assert (await api.get(company_url(demo, f"/documents/{gst}/file"))).status_code == 404


async def test_projects(api: AsyncClient, demo: dict[str, uuid.UUID]) -> None:
    projects = (await api.get(company_url(demo, "/projects"))).json()
    # Newest first; only projects with a completion certificate say so.
    assert [p["title"] for p in projects] == [
        "Office networking and CCTV",
        "UPS supply and installation, 40 sites",
        "Supply of 80 desktop computers",
    ]
    assert [p["certificate_on_file"] for p in projects] == [False, True, True]
    r = await api.post(
        company_url(demo, "/projects"),
        json={"title": "City CCTV, 220 cameras", "client_name": "Smart City",
              "client_type": "state_govt", "value": "3800000", "end_date": "2026-03-31"},
    )  # fmt: skip
    assert r.status_code == 201 and r.json()["certificate_on_file"] is False
    assert len((await api.get(company_url(demo, "/projects"))).json()) == 4
    bad = {"title": "Bad dates", "client_name": "X", "client_type": "psu", "value": "1",
           "start_date": "2026-05-01", "end_date": "2026-01-01"}  # fmt: skip
    assert (await api.post(company_url(demo, "/projects"), json=bad)).status_code == 422


# --- dashboard, matches, activity, analyses --------------------------------------------


async def _analysis(
    sessions: async_sessionmaker[AsyncSession],
    company_id: uuid.UUID,
    tender_id: uuid.UUID,
    **kw: object,
) -> uuid.UUID:
    async with sessions() as s:
        a = Analysis(
            company_id=company_id, tender_id=tender_id, model_name="fake",
            prompt_version="bid-v3", **kw,
        )  # fmt: skip
        s.add(a)
        await s.commit()
        return a.id


async def test_dashboard_matches_activity(
    api: AsyncClient,
    demo: dict[str, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    mcp_deps: ServerDeps,
    embedder: FakeEmbedder,
) -> None:
    await seed_listings(sessions)
    await ensure_listing_embeddings(sessions, embedder)
    await run_matching(
        demo["company"],
        llm=match_llm(),
        sessions=sessions,
        tender_mcp=tender_server(mcp_deps),
        company_mcp=company_server(mcp_deps),
        settings=MatchSettings(min_similarity=0.0),
    )
    matches = (await api.get(company_url(demo, "/matches"), params={"min_score": 60})).json()
    assert matches and all(m["eligibility"]["status"] == "not_analysed" for m in matches)
    assert all(m["pdf_status"] in {"none", "processing", "parsed", "failed"} for m in matches)

    top = uuid.UUID(matches[0]["tender_id"])
    # An earlier analysis of the same tender: it must not count twice anywhere.
    older = await _analysis(
        sessions, demo["company"], top,
        status=AnalysisStatus.AWAITING_DECISION, recommendation=Recommendation.NEEDS_REVIEW,
        # Explicit: in a test, every row shares one transaction's now().
        created_at=datetime.now(UTC) - timedelta(hours=1),
        updated_at=datetime.now(UTC) - timedelta(hours=1),
    )  # fmt: skip
    aid = await _analysis(
        sessions, demo["company"], top,
        status=AnalysisStatus.AWAITING_DECISION, recommendation=Recommendation.NEEDS_REVIEW,
        requirements=[{"id": "R1", "category": "certificate", "mandatory": True,
                       "citation_verified": True}],
        check_results=[{"requirement_id": "R1", "status": "missing_doc"}],
        missing_documents=[{"doc_type": "iso"}],
    )  # fmt: skip
    chip = (await api.get(company_url(demo, "/matches"))).json()
    chip_by_tender = {m["tender_id"]: m["eligibility"] for m in chip}
    assert chip_by_tender[str(top)] == {
        "status": "missing_docs", "label": "1 document missing", "analysis_id": str(aid)
    }  # fmt: skip
    a = (await api.get(f"/analyses/{aid}")).json()
    assert a["headline"] == "Bid, after you get one missing document"

    d = (await api.get(company_url(demo, "/dashboard"))).json()
    assert d["new_matches"]["value"] == len(matches)
    assert (
        d["new_matches"]["detail"].startswith("from ")
        and "tenders scanned" in d["new_matches"]["detail"]
    )
    assert d["bids_in_progress"]["value"] == 1
    assert d["documents_expiring"]["value"] == 1
    assert d["documents_expiring"]["detail"].startswith("ISO 9001:2015 certificate · expired")
    # Demo listing L-30 closes tomorrow but is filtered out (3-day minimum), so
    # "closing soon" counts only matched tenders: whatever it is, it's consistent.
    soon = [
        m for m in matches
        if m["bid_deadline"]
        and datetime.fromisoformat(m["bid_deadline"]) <= datetime.now(UTC) + timedelta(days=7)
    ]  # fmt: skip
    assert d["closing_soon"]["value"] == len(soon)

    async with sessions() as s:
        s.add(
            AuditLog(tool="notify.email", input={"company_id": str(demo["company"]), "matches": 7})
        )
        await s.commit()
    feed = (await api.get(company_url(demo, "/activity"))).json()
    texts = [i["text"] for i in feed]
    assert any(t.startswith("Checked ") for t in texts)
    assert any(t.startswith("Filtered to ") for t in texts)
    assert any(t.startswith("Ranked top 20") for t in texts)
    assert "Daily digest sent by Email" in texts
    ready = next(i for i in feed if i["text"].startswith("Analysis ready"))
    assert ready["highlight"] and ready["analysis_id"] == str(aid)
    times = [i["at"] for i in feed]
    assert times == sorted(times, reverse=True)

    listed = (await api.get(company_url(demo, "/analyses"))).json()
    assert [x["id"] for x in listed] == [str(aid), str(older)]  # every run, newest first
    assert sum(i["text"].startswith("Analysis ready") for i in feed) == 1
    assert listed[0]["headline"] == "Bid, after you get one missing document"


# --- tenders ---------------------------------------------------------------------------


async def test_tender_search_detail_and_pdf(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    found = (await api.get("/tenders", params={"q": "desktop"})).json()
    assert any(t["source_ref"] == "DEMO-DESKTOPS-2026" for t in found)
    pdfs = {t["source_ref"]: t["pdf_status"] for t in (await api.get("/tenders")).json()}
    assert pdfs["DEMO-DESKTOPS-2026"] == "parsed"
    assert pdfs["GEM/2026/B/7654399"] == "none"  # no document link stored

    # A GeM listing with its public document link: analysable, PDF fetched on demand.
    gem = uuid.uuid4()
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                id=gem, source=TenderSource.GEM, source_ref="GEM/2026/B/2", title="t",
                source_url="https://bidplus.gem.gov.in/showbidDocument/2",
            )
        )  # fmt: skip
    assert (await api.get(f"/tenders/{gem}")).json()["pdf_status"] == "available"
    listed = {t["id"]: t["pdf_status"] for t in (await api.get("/tenders")).json()}
    assert listed[str(gem)] == "available"
    assert (await api.get("/tenders", params={"q": "desktop zzzz"})).json() == []
    # LIKE wildcards are literal characters, not "match anything".
    assert (await api.get("/tenders", params={"q": "%"})).json() == []

    tid = demo["DEMO-DESKTOPS-2026"]
    t = (await api.get(f"/tenders/{tid}")).json()
    assert t["documents"] and t["documents"][0]["page_count"]
    doc = t["documents"][0]["id"]
    pdf = await api.get(f"/tenders/{tid}/documents/{doc}/file")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert pdf.headers["content-disposition"].startswith("inline")
    assert (await api.get(f"/tenders/{uuid.uuid4()}")).status_code == 404
    other = uuid.uuid4()
    assert (await api.get(f"/tenders/{tid}/documents/{other}/file")).status_code == 404
    async with sessions() as s:
        assert await s.get(Tender, tid) is not None


async def test_open_search_hides_tenders_past_their_deadline(
    api: AsyncClient, demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    # Still OPEN (the nightly job hasn't run yet) but nobody can bid any more.
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                source=TenderSource.GEM, source_ref="GEM/2026/B/LATE", title="Closed this morning",
                bid_deadline=datetime.now(UTC) - timedelta(hours=2),
            )
        )  # fmt: skip
    refs = {t["source_ref"] for t in (await api.get("/tenders")).json()}
    assert "GEM/2026/B/LATE" not in refs and "DEMO-DESKTOPS-2026" in refs


async def test_cors_allows_only_the_web_app(api: AsyncClient) -> None:
    ok = await api.options(
        "/companies",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    evil = await api.options(
        "/companies",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in evil.headers
