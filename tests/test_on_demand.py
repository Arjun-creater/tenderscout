"""Downloading a tender's PDF when it's analysed. A fake portal (httpx
MockTransport) serves fixture PDFs: no real portal is ever called."""

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.runner import create_analysis
from apps.worker.tasks.analysis import FETCH_STEP, prepare_tender
from core.embeddings import FakeEmbedder
from core.events import InMemoryEventBus
from core.storage import InMemoryObjectStore
from db.models import Analysis, Tender, TenderChunk, TenderDocument
from db.models.enums import AnalysisStatus, ParseStatus, TenderSource
from ingestion.fetchers.http import PoliteHttpClient
from ingestion.on_demand import TenderNotReadyError, ensure_tender_pdf
from ingestion.parsing.ocr import FakeOcr

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]
DOC_URL = "https://bidplus.gem.gov.in/showbidDocument/7654321"


Respond = Callable[[httpx.Request], httpx.Response]


def portal(respond: Respond) -> tuple[PoliteHttpClient, list[str]]:
    """A fake portal that allows everything in robots.txt and records the paths asked for."""
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /resources/\n")
        asked.append(request.url.path)
        return respond(request)

    http = PoliteHttpClient(
        "TestBot/1.0", min_interval_s=0.0, backoff_s=0.0, transport=httpx.MockTransport(handler)
    )
    return http, asked


async def gem_tender(sessions: Sessions, source_url: str | None = DOC_URL) -> uuid.UUID:
    tid = uuid.uuid4()
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                id=tid,
                source=TenderSource.GEM,
                source_ref=f"GEM/2026/B/{tid.hex[:7]}",
                title="Desktop Computers (Q2)",
                source_url=source_url,
            )
        )
    return tid


async def ensure(
    sessions: Sessions,
    tid: uuid.UUID,
    http: PoliteHttpClient,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    **kw: Any,
) -> bool:
    return await ensure_tender_pdf(
        sessions, tid, http=http, store=store, embedder=embedder, ocr=FakeOcr(), **kw
    )


async def prepare(
    analysis_id: uuid.UUID,
    sessions: Sessions,
    events: InMemoryEventBus,
    http: PoliteHttpClient,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
) -> bool:
    return await prepare_tender(
        analysis_id, sessions, events, http=http, store=store, embedder=embedder, ocr=FakeOcr()
    )


async def analysis_for(sessions: Sessions, company: uuid.UUID, tender: uuid.UUID) -> uuid.UUID:
    row = await create_analysis(sessions, company_id=company, tender_id=tender, model_name="fake")
    return row.id


async def test_downloads_reads_and_then_reuses_the_pdf(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    tid = await gem_tender(sessions)
    http, asked = portal(lambda _: httpx.Response(200, content=fixture_pdf("text_tender.pdf")))
    calls: list[str] = []

    async def on_download() -> None:
        calls.append("download")

    async with http:
        got = await ensure(sessions, tid, http, store, embedder, on_download=on_download)
        assert got is True and calls == ["download"]
        assert asked == ["/showbidDocument/7654321"]

        async with sessions() as s:
            doc = await s.scalar(select(TenderDocument).where(TenderDocument.tender_id == tid))
            assert doc is not None and doc.parse_status is ParseStatus.PARSED
            chunks = await s.scalar(select(func.count()).where(TenderChunk.tender_id == tid))
        assert chunks and chunks > 0

        # Analysing again reuses the stored PDF: no second download.
        again = await ensure(sessions, tid, http, store, embedder)
        assert again is False and asked == ["/showbidDocument/7654321"]


async def test_a_stored_reverse_auction_downloads_its_parent_bids_pdf(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    # Stored before the fix: source_url is the auction's own (empty) document.
    tid = uuid.uuid4()
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                id=tid, source=TenderSource.GEM, source_ref="GEM/2026/R/787889", title="RA",
                source_url="https://bidplus.gem.gov.in/showbidDocument/10298190",
                raw_meta={"b_id": [10298190], "b_bid_type": [2], "b_id_parent": [10163152],
                          "b_bid_number": ["GEM/2026/R/787889"]},
            )
        )  # fmt: skip

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/10163152"):
            return httpx.Response(200, content=fixture_pdf("text_tender.pdf"))
        return httpx.Response(200, content=b"")

    http, asked = portal(respond)
    async with http:
        assert await ensure(sessions, tid, http, store, embedder) is True
    assert asked == ["/showbidDocument/10163152"]


async def test_never_downloads_from_a_portal_without_public_documents(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    async with sessions() as s, s.begin():
        tid = uuid.uuid4()
        s.add(
            Tender(
                id=tid, source=TenderSource.CPPP, source_ref="CPPP/1", title="t",
                source_url="https://eprocure.gov.in/some/tender",
            )
        )  # fmt: skip
    http, asked = portal(lambda _: httpx.Response(200, content=b"%PDF-1.7"))
    async with http:
        with pytest.raises(
            TenderNotReadyError, match="Upload the tender PDF from the Tenders page"
        ):
            await ensure(sessions, tid, http, store, embedder)
    assert asked == []


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, text="<html>Session expired</html>"), "Couldn't download"),
        # What GeM sends for a reverse auction's own link: a PDF name, no bytes.
        (
            httpx.Response(200, content=b"", headers={"content-type": "application/pdf"}),
            "returned an empty file",
        ),
        (httpx.Response(403), "didn't allow the download"),
    ],
)
async def test_download_failures_ask_the_person_to_attach_the_pdf(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    response: httpx.Response,
    message: str,
) -> None:
    tid = await gem_tender(sessions)
    http, _ = portal(lambda _: response)
    async with http:
        with pytest.raises(TenderNotReadyError, match=message) as err:
            await ensure(sessions, tid, http, store, embedder)
    assert "Upload the tender PDF from the Tenders page" in str(err.value)
    async with sessions() as s:
        assert await s.scalar(select(func.count()).where(TenderDocument.tender_id == tid)) == 0


async def test_waits_for_a_pdf_another_worker_is_reading(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    tid = await gem_tender(sessions)
    async with sessions() as s, s.begin():
        s.add(
            TenderDocument(
                tender_id=tid, filename="t.pdf", file_key="k", sha256="0" * 64,
                parse_status=ParseStatus.PROCESSING,
            )
        )  # fmt: skip
    http, asked = portal(lambda _: httpx.Response(500))
    async with http:
        with pytest.raises(TenderNotReadyError, match="taking too long"):
            await ensure(sessions, tid, http, store, embedder, wait_s=0.0, poll_s=0.0)
    assert asked == []  # it waited; it didn't download a second copy


async def test_prepare_tender_reports_the_download_step_or_the_failure(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    demo: dict[str, uuid.UUID],
    fixture_pdf: Callable[[str], bytes],
) -> None:
    events = InMemoryEventBus()

    # Success: "running" with the step name, then the step done.
    tid = await gem_tender(sessions)
    ok = await analysis_for(sessions, demo["company"], tid)
    http, _ = portal(lambda _: httpx.Response(200, content=fixture_pdf("text_tender.pdf")))
    async with http:
        assert await prepare(ok, sessions, events, http, store, embedder)
    seen = [(e.event, e.data) for e in await events.read(ok, None)]
    assert seen == [
        ("status", {"status": AnalysisStatus.RUNNING, "step": FETCH_STEP}),
        ("node", {"node": FETCH_STEP}),
    ]

    # Failure: the analysis is failed with a reason the person can act on.
    no_link = await gem_tender(sessions, source_url=None)
    bad = await analysis_for(sessions, demo["company"], no_link)
    async with http:
        assert not await prepare(bad, sessions, events, http, store, embedder)
    async with sessions() as s:
        row = await s.get(Analysis, bad)
    assert row is not None and row.status is AnalysisStatus.FAILED
    assert row.error and "Upload the tender PDF from the Tenders page" in row.error
    assert [e.event for e in await events.read(bad, None)] == ["failed"]
