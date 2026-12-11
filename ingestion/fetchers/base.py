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

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http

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
