"""Fetch runner against the test DB, with a fake fetcher and mocked downloads."""

from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.storage import InMemoryObjectStore
from db.models import Tender, TenderDocument
from db.models.enums import TenderSource
from ingestion.fetchers.base import TenderFetcher, TenderListing
from ingestion.fetchers.http import FetchError, PoliteHttpClient
from ingestion.fetchers.runner import run_fetcher

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]


class FakeFetcher(TenderFetcher):
    source = TenderSource.STATE

    def __init__(self, http: PoliteHttpClient, listings: list[TenderListing]) -> None:
        super().__init__(http)
        self.listings = listings

    async def list_tenders(self, max_pages: int) -> AsyncIterator[TenderListing]:
        for listing in self.listings:
            yield listing


def _listing(ref: str, title: str = "Road repair", doc: str | None = None) -> TenderListing:
    return TenderListing(
        source=TenderSource.STATE,
        source_ref=ref,
        title=title,
        document_urls=[doc or f"https://portal.example/docs/{ref}"],
    )


def _http(pdf: bytes) -> PoliteHttpClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path.endswith("not-a-pdf"):
            return httpx.Response(200, text="<html>error page</html>")
        return httpx.Response(200, content=pdf + request.url.path.encode())  # unique per URL

    return PoliteHttpClient("TestBot", min_interval_s=0, transport=httpx.MockTransport(handler))


async def _tenders(sessions: Sessions) -> list[Tender]:
    async with sessions() as s:
        return list(await s.scalars(select(Tender).order_by(Tender.source_ref)))


async def test_new_listings_are_stored_and_documents_downloaded(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    async with _http(fixture_pdf("text_tender.pdf")) as http:
        fetcher = FakeFetcher(http, [_listing("T-1"), _listing("T-2")])
        stats = await run_fetcher(fetcher, sessions, store, max_pages=1, max_documents=10)

    assert (stats.listings_seen, stats.tenders_new, stats.tenders_updated) == (2, 2, 0)
    assert len(stats.documents_new) == 2
    assert len(store.objects) == 2
    async with sessions() as s:
        docs = list(await s.scalars(select(TenderDocument)))
    assert {d.id for d in docs} == set(stats.documents_new)


async def test_second_run_updates_instead_of_duplicating(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    async with _http(fixture_pdf("text_tender.pdf")) as http:
        await run_fetcher(FakeFetcher(http, [_listing("T-1")]), sessions, store, 1, 10)
        stats = await run_fetcher(
            FakeFetcher(http, [_listing("T-1", title="Road repair (corrected)")]),
            sessions,
            store,
            1,
            10,
        )

    assert (stats.tenders_new, stats.tenders_updated, stats.documents_new) == (0, 1, [])
    [tender] = await _tenders(sessions)
    assert tender.title == "Road repair (corrected)"


async def test_document_downloads_are_capped_per_run(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    async with _http(fixture_pdf("text_tender.pdf")) as http:
        listings = [_listing(f"T-{i}") for i in range(5)]
        stats = await run_fetcher(FakeFetcher(http, listings), sessions, store, 1, max_documents=2)

    assert stats.tenders_new == 5  # every listing is still recorded
    assert len(stats.documents_new) == 2


async def test_bad_document_is_recorded_and_the_run_continues(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    async with _http(fixture_pdf("text_tender.pdf")) as http:
        listings = [_listing("T-1", doc="https://portal.example/not-a-pdf"), _listing("T-2")]
        stats = await run_fetcher(FakeFetcher(http, listings), sessions, store, 1, 10)

    assert stats.tenders_new == 2
    assert len(stats.documents_new) == 1
    assert stats.errors and "not a PDF" in stats.errors[0]


class FlakyFetcher(FakeFetcher):
    """Yields its listings, then the portal drops the connection on the next page."""

    async def list_tenders(self, max_pages: int) -> AsyncIterator[TenderListing]:
        for listing in self.listings:
            yield listing
        raise FetchError("POST https://portal.example/page-2: Server disconnected")


async def test_a_failed_listing_page_keeps_what_was_already_fetched(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    # Seen on GeM: page 4 of the listing disconnected. Before, the whole run
    # raised and the PDFs already downloaded were never queued for reading.
    async with _http(fixture_pdf("text_tender.pdf")) as http:
        fetcher = FlakyFetcher(http, [_listing("T-1"), _listing("T-2")])
        stats = await run_fetcher(fetcher, sessions, store, max_pages=5, max_documents=10)

    assert stats.stopped_early is True
    assert (stats.listings_seen, stats.tenders_new) == (2, 2)
    assert len(stats.documents_new) == 2  # returned, so the task queues them
    assert any("listing stopped early" in e for e in stats.errors)
    assert [t.source_ref for t in await _tenders(sessions)] == ["T-1", "T-2"]
