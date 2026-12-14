"""GeM (Government e-Marketplace) public "All Bids" listing.

How the public page works (no login, no CAPTCHA): https://bidplus.gem.gov.in/all-bids
renders an empty shell plus a CSRF token, then its own JavaScript POSTs to
/all-bids-data to get bids as JSON (a Solr response). We do the same two
requests a browser does, through PoliteHttpClient (robots.txt, rate limit,
honest User-Agent). Bid documents are public at /showbidDocument/<b_id>.

NOTE: field names below follow GeM's Solr documents as commonly observed. The
test fixture tests/fixtures/gem_all_bids.json is reconstructed, not recorded;
replace it with a real response saved from the browser to confirm the mapping.
Solr returns most fields as one-element lists, hence `_first`.
"""

import json
import re
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from db.models.enums import TenderSource
from ingestion.fetchers.base import TenderFetcher, TenderListing, register_fetcher
from ingestion.fetchers.http import FetchError

BASE = "https://bidplus.gem.gov.in"
LISTING_PAGE = f"{BASE}/all-bids"
DATA_URL = f"{BASE}/all-bids-data"
DOC_URL = f"{BASE}/showbidDocument/{{b_id}}"
PAGE_SIZE = 10  # GeM returns 10 bids per page

# Two passes per run (the sort names come from the listing page's own JavaScript):
# - newest published first: run daily, this catches every new bid on its first
#   day with its whole bidding window ahead, and it stays stored until it
#   closes, so coverage builds up day by day;
# - latest closing first: bids with the most time left, which fills in those
#   published before we started fetching.
# Not "closing soonest": those pages are bids closing within hours, which
# matching skips anyway (MATCH_MIN_DAYS_TO_DEADLINE).
SORTS = ("Bid-Start-Date-Latest", "Bid-End-Date-Latest")

_CSRF = re.compile(
    r"""csrf_bd_gem_nk['"]?\s*(?:[:=,]|value=)\s*['"]([0-9a-fA-F]{16,})['"]"""
    r"""|name=["']csrf_bd_gem_nk["'][^>]*value=["']([0-9a-fA-F]{16,})["']"""
)


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _parse_dt(value: Any) -> datetime | None:
    v = _first(value)
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def extract_csrf(html: str) -> str:
    m = _CSRF.search(html)
    if not m:
        raise FetchError("GeM listing page: CSRF token not found (page layout changed?)")
    return m.group(1) or m.group(2)


def is_reverse_auction(doc: dict[str, Any]) -> bool:
    """A reverse auction (GEM/yyyy/R/..., b_bid_type 2): the price round after a bid."""
    number = str(_first(doc.get("b_bid_number")))
    return str(_first(doc.get("b_bid_type"))) == "2" or "/R/" in number


def document_b_id(doc: dict[str, Any]) -> Any:
    """The bid whose document holds the tender terms.

    A reverse auction (bid number GEM/yyyy/R/..., b_bid_type 2) is the price
    round that follows a bid; its own /showbidDocument link answers 200 with
    an EMPTY body. The terms, eligibility criteria included, are in the
    parent bid's document (b_id_parent), so that is the one to read.
    """
    parent = _first(doc.get("b_id_parent"))
    return parent if is_reverse_auction(doc) and parent else _first(doc.get("b_id"))


def parse_bid(doc: dict[str, Any]) -> TenderListing | None:
    bid_number = _first(doc.get("b_bid_number"))
    b_id = _first(doc.get("b_id"))
    if not bid_number or not b_id:
        return None  # malformed row; skip rather than store something unciteable
    doc_url = DOC_URL.format(b_id=document_b_id(doc))
    ministry = _first(doc.get("ba_official_details_minName"))
    department = _first(doc.get("ba_official_details_deptName"))
    category = _first(doc.get("b_category_name"))
    return TenderListing(
        source=TenderSource.GEM,
        source_ref=str(bid_number),
        title=str(category or bid_number),
        organization=" / ".join(str(x) for x in (ministry, department) if x) or None,
        category=str(category) if category else None,
        published_at=_parse_dt(doc.get("final_start_date_sort")),
        bid_deadline=_parse_dt(doc.get("final_end_date_sort")),
        source_url=doc_url,
        document_urls=[doc_url],
        raw=doc,
    )


@register_fetcher
class GemFetcher(TenderFetcher):
    source = TenderSource.GEM
    public_documents = True  # /showbidDocument/<b_id> needs no login or CAPTCHA

    @classmethod
    def document_url(cls, source_url: str, raw_meta: dict[str, Any] | None) -> str:
        # Tenders stored before reverse auctions were handled still carry the
        # auction's own (empty) link; the stored listing names the parent bid.
        if raw_meta and _first(raw_meta.get("b_id")):
            return DOC_URL.format(b_id=document_b_id(raw_meta))
        return source_url

    async def list_tenders(self, max_pages: int) -> AsyncIterator[TenderListing]:
        """Up to `max_pages` pages in each of SORTS, each bid once."""
        page_html = (await self.http.get(LISTING_PAGE)).text
        token = extract_csrf(page_html)
        seen: set[str] = set()
        for sort in SORTS:
            async for doc in self._docs(token, sort, max_pages):
                # A reverse auction is open only to the parent bid's participants,
                # so it is never a new opportunity for anyone using TenderScout.
                if is_reverse_auction(doc):
                    continue
                listing = parse_bid(doc)
                if listing and listing.source_ref not in seen:
                    seen.add(listing.source_ref)
                    yield listing

    async def _docs(self, token: str, sort: str, max_pages: int) -> AsyncIterator[dict[str, Any]]:
        for page in range(1, max_pages + 1):
            payload = {
                "page": page,
                "param": {"searchBid": "", "searchType": "fullText"},
                "filter": {
                    "bidStatusType": "ongoing_bids",
                    "byType": "all",
                    "highBidValue": "",
                    "byEndDate": {"from": "", "to": ""},
                    "sort": sort,
                },
            }
            resp = await self.http.post(
                DATA_URL,
                data={"payload": json.dumps(payload), "csrf_bd_gem_nk": token},
                headers={"X-Requested-With": "XMLHttpRequest", "Referer": LISTING_PAGE},
            )
            try:
                body = resp.json()["response"]["response"]
                docs: list[dict[str, Any]] = body["docs"]
            except (ValueError, KeyError, TypeError) as exc:
                raise FetchError(f"GeM all-bids-data: unexpected response shape ({exc!r})") from exc
            for doc in docs:
                yield doc
            if len(docs) < PAGE_SIZE or page * PAGE_SIZE >= int(body.get("numFound", 0)):
                return
