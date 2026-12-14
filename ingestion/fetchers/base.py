"""Fetcher interface + registry.

Adding a portal = one module with a TenderFetcher subclass decorated with
@register_fetcher. The runner, scheduling, storage and dedup are shared, so a
fetcher only knows how to turn a portal's public listing into TenderListings.
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from db.models.enums import TenderSource
from ingestion.fetchers.http import PoliteHttpClient

# Fetched tenders are shared, so nobody attaches files to them (Phase 12d): when
# the portal won't give us the PDF, the person uploads it as their own tender.
UPLOAD_IT = (
    "Upload the tender PDF from the Tenders page to analyse it; only your company will see it."
)


class TenderListing(BaseModel):
    """What a listing page tells us about one tender, before any PDF is read."""

    source: TenderSource
    source_ref: str  # portal's own id; (source, source_ref) is our dedup key
    title: str
    organization: str | None = None
    category: str | None = None
    location: str | None = None
    published_at: datetime | None = None
    bid_deadline: datetime | None = None
    value_estimate: Decimal | None = None
    source_url: str | None = None
    document_urls: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)  # lossless copy of portal fields


class TenderFetcher(ABC):
    source: ClassVar[TenderSource]
    # True only if the portal serves bid documents to anyone, with no login or
    # CAPTCHA. Then TenderScout downloads a tender's PDF itself when it's
    # analysed; otherwise the person attaches the PDF they downloaded.
    public_documents: ClassVar[bool] = False

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http

    @classmethod
    def document_url(cls, source_url: str, raw_meta: dict[str, Any] | None) -> str:
        """The URL of the tender's PDF. Usually source_url; a portal can
        override it when the listing points somewhere else (GeM reverse
        auctions)."""
        return source_url

    @abstractmethod
    def list_tenders(self, max_pages: int) -> AsyncIterator[TenderListing]:
        """Yield listings from public pages, newest first, up to max_pages pages."""


FETCHERS: dict[str, type[TenderFetcher]] = {}


def register_fetcher[F: type[TenderFetcher]](cls: F) -> F:
    FETCHERS[cls.source.value] = cls
    return cls


def get_fetcher_class(source: str) -> type[TenderFetcher]:
    # Import portal modules so their @register_fetcher decorators run.
    from ingestion.fetchers import gem  # noqa: F401

    try:
        return FETCHERS[source]
    except KeyError:
        raise ValueError(f"no fetcher for {source!r}; have {sorted(FETCHERS)}") from None


def public_document_url(
    source: str, source_url: str | None, raw_meta: dict[str, Any] | None = None
) -> str | None:
    """Where TenderScout may download this tender's PDF itself, or None.

    Fetchers store the document link as the tender's source_url (GeM:
    /showbidDocument/<id>), and the fetcher may correct it from the stored
    listing (`raw_meta`). Manual uploads and unknown portals have none.
    """
    if not source_url:
        return None
    try:
        fetcher = get_fetcher_class(source)
    except ValueError:
        return None
    return fetcher.document_url(source_url, raw_meta) if fetcher.public_documents else None
