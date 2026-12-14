"""Fetcher layer with a mocked network. No real portal is ever contacted."""

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from db.models.enums import TenderSource
from ingestion.fetchers.base import get_fetcher_class
from ingestion.fetchers.gem import GemFetcher, extract_csrf, parse_bid
from ingestion.fetchers.http import AccessDeniedError, FetchError, PoliteHttpClient

FIXTURES = Path(__file__).parent / "fixtures"
GEM_HTML = (FIXTURES / "gem_all_bids.html").read_text()
GEM_JSON = json.loads((FIXTURES / "gem_all_bids.json").read_text())
GEM_ROBOTS = "User-agent: *\nDisallow: /resources/\n"  # as served by bidplus.gem.gov.in

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, **kw: float) -> PoliteHttpClient:
    opts = {"min_interval_s": 0.0, "backoff_s": 0.0, **kw}
    return PoliteHttpClient("TestBot/1.0", transport=httpx.MockTransport(handler), **opts)  # type: ignore[arg-type]


def _robots(rules: str = "", status: int = 200) -> Callable[[httpx.Request], httpx.Response | None]:
    def maybe(request: httpx.Request) -> httpx.Response | None:
        if request.url.path == "/robots.txt":
            return httpx.Response(status, text=rules)
        return None

    return maybe


# --- GeM parsing --------------------------------------------------------------


def test_parse_bid_maps_solr_fields() -> None:
    listing = parse_bid(GEM_JSON["response"]["response"]["docs"][0])
    assert listing is not None
    assert listing.source is TenderSource.GEM
    assert listing.source_ref == "GEM/2026/B/7654321"
    assert listing.title == "Desktop Computers (Q2)"
    assert listing.organization == (
        "Ministry of Electronics and Information Technology / "
        "Department of Electronics and Information Technology"
    )
    assert listing.bid_deadline == datetime(2026, 12, 30, 11, 0, tzinfo=UTC)
    assert listing.document_urls == ["https://bidplus.gem.gov.in/showbidDocument/7654321"]
    assert listing.raw["b_total_quantity"] == [120]


def test_a_reverse_auction_points_at_its_parent_bids_document() -> None:
    ra = {
        "b_id": [10298190],
        "b_bid_number": ["GEM/2026/R/787889"],
        "b_bid_type": [2],
        "b_id_parent": [10163152],
    }
    listing = parse_bid(ra)
    assert listing is not None and listing.source_ref == "GEM/2026/R/787889"
    assert listing.document_urls == ["https://bidplus.gem.gov.in/showbidDocument/10163152"]
    # An ordinary bid keeps its own document, parent or not.
    bid = {**ra, "b_bid_number": ["GEM/2026/B/1"], "b_bid_type": [1]}
    assert (
        GemFetcher.document_url("x", bid) == "https://bidplus.gem.gov.in/showbidDocument/10298190"
    )
    assert GemFetcher.document_url("kept", None) == "kept"


async def test_gem_listing_skips_reverse_auctions() -> None:
    # Only the parent bid's participants can join a reverse auction.
    ra = {**GEM_JSON["response"]["response"]["docs"][0], "b_bid_number": ["GEM/2026/R/9"],
          "b_bid_type": [2], "b_id": [99]}  # fmt: skip
    body = json.loads(json.dumps(GEM_JSON))
    body["response"]["response"]["docs"].insert(0, ra)
    body["response"]["response"]["numFound"] = len(body["response"]["response"]["docs"])

    def handler(request: httpx.Request) -> httpx.Response:
        if r := _robots(GEM_ROBOTS)(request):
            return r
        if request.method == "GET":
            return httpx.Response(200, text=GEM_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, json=body)

    async with _client(handler) as http:
        listings = [x async for x in GemFetcher(http).list_tenders(max_pages=1)]

    assert "GEM/2026/R/9" not in [x.source_ref for x in listings]
    assert [x.source_ref for x in listings] == ["GEM/2026/B/7654321", "GEM/2026/B/7654322"]


def test_parse_bid_skips_rows_without_a_bid_number() -> None:
    assert parse_bid(GEM_JSON["response"]["response"]["docs"][2]) is None


def test_extract_csrf() -> None:
    assert extract_csrf(GEM_HTML) == "8f14e45fceea167a5a36dedd4bea2543"
    assert extract_csrf("var csrf_bd_gem_nk = 'abcdef0123456789abcd';") == "abcdef0123456789abcd"
    with pytest.raises(FetchError):
        extract_csrf("<html>no token</html>")


async def test_gem_fetcher_does_what_the_browser_does() -> None:
    posts: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if r := _robots(GEM_ROBOTS)(request):
            return r
        if request.method == "GET" and request.url.path == "/all-bids":
            return httpx.Response(200, text=GEM_HTML, headers={"content-type": "text/html"})
        if request.method == "POST" and request.url.path == "/all-bids-data":
            posts.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json=GEM_JSON)
        return httpx.Response(404)

    async with _client(handler) as http:
        listings = [x async for x in GemFetcher(http).list_tenders(max_pages=5)]

    # Both sort orders return the same bids here: each is listed once.
    assert [x.source_ref for x in listings] == ["GEM/2026/B/7654321", "GEM/2026/B/7654322"]
    # numFound=3 fits in one page: one request per sort order, no pointless second page.
    assert len(posts) == 2
    assert posts[0]["csrf_bd_gem_nk"] == ["8f14e45fceea167a5a36dedd4bea2543"]
    payloads = [json.loads(p["payload"][0]) for p in posts]
    assert [p["page"] for p in payloads] == [1, 1]
    # Newest published first (each new bid on its first day), then latest closing.
    assert [p["filter"]["sort"] for p in payloads] == [
        "Bid-Start-Date-Latest",
        "Bid-End-Date-Latest",
    ]


async def test_gem_fetcher_pages_through_each_sort_order() -> None:
    def page(sort: str, n: int) -> dict[str, object]:
        docs = [
            {"b_id": [f"{sort}{n}{i}"], "b_bid_number": [f"GEM/2026/B/{sort[4:9]}-{n}-{i}"],
             "b_category_name": ["Laptops"], "b_bid_type": [1]}
            for i in range(10)
        ]  # fmt: skip
        return {"response": {"response": {"numFound": 1000, "docs": docs}}}

    seen: list[tuple[str, int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if r := _robots(GEM_ROBOTS)(request):
            return r
        if request.method == "GET":
            return httpx.Response(200, text=GEM_HTML, headers={"content-type": "text/html"})
        payload = json.loads(parse_qs(request.content.decode())["payload"][0])
        sort, n = payload["filter"]["sort"], payload["page"]
        seen.append((sort, n))
        return httpx.Response(200, json=page(sort, n))

    async with _client(handler) as http:
        listings = [x async for x in GemFetcher(http).list_tenders(max_pages=3)]

    assert seen == [
        (s, n) for s in ("Bid-Start-Date-Latest", "Bid-End-Date-Latest") for n in (1, 2, 3)
    ]
    assert len(listings) == 60 == len({x.source_ref for x in listings})


async def test_gem_unexpected_json_shape_is_a_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if r := _robots(GEM_ROBOTS)(request):
            return r
        if request.method == "GET":
            return httpx.Response(200, text=GEM_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, json={"error": "something changed"})

    async with _client(handler) as http:
        with pytest.raises(FetchError, match="unexpected response shape"):
            _ = [x async for x in GemFetcher(http).list_tenders(max_pages=1)]


def test_registry() -> None:
    assert get_fetcher_class("gem") is GemFetcher
    with pytest.raises(ValueError, match="no fetcher"):
        get_fetcher_class("nope")


# --- Polite HTTP client ---------------------------------------------------------


async def test_robots_disallow_blocks_without_requesting_the_page() -> None:
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        return _robots("User-agent: *\nDisallow: /private/")(request) or httpx.Response(200)

    async with _client(handler) as http:
        with pytest.raises(AccessDeniedError, match="robots"):
            await http.get("https://portal.example/private/list")
        await http.get("https://portal.example/public/list")
    assert hits == ["/robots.txt", "/public/list"]  # robots fetched once, private never hit


@pytest.mark.parametrize(("status", "allowed"), [(404, True), (500, False)])
async def test_robots_status_semantics(status: int, allowed: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _robots(status=status)(request) or httpx.Response(200)

    async with _client(handler) as http:
        if allowed:
            assert (await http.get("https://portal.example/x")).status_code == 200
        else:
            with pytest.raises(AccessDeniedError):
                await http.get("https://portal.example/x")


async def test_403_is_never_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if r := _robots()(request):
            return r
        calls += 1
        return httpx.Response(403)

    async with _client(handler) as http:
        with pytest.raises(AccessDeniedError):
            await http.get("https://portal.example/x")
    assert calls == 1


async def test_captcha_page_stops_the_fetch() -> None:
    page = '<form><div class="g-recaptcha" data-sitekey="x"></div></form>'

    def handler(request: httpx.Request) -> httpx.Response:
        return _robots()(request) or httpx.Response(
            200, text=page, headers={"content-type": "text/html"}
        )

    async with _client(handler) as http:
        with pytest.raises(AccessDeniedError, match="CAPTCHA"):
            await http.get("https://portal.example/x")


async def test_transient_errors_are_retried() -> None:
    responses = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, text="ok")])

    def handler(request: httpx.Request) -> httpx.Response:
        return _robots()(request) or next(responses)

    async with _client(handler) as http:
        assert (await http.get("https://portal.example/x")).text == "ok"


async def test_rate_limit_spaces_requests_to_the_same_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _robots()(request) or httpx.Response(200)

    async with _client(handler, min_interval_s=0.1) as http:
        start = time.monotonic()
        await http.get("https://portal.example/a")  # robots.txt + /a
        await http.get("https://portal.example/b")
    assert time.monotonic() - start >= 0.2  # three requests, two gaps
