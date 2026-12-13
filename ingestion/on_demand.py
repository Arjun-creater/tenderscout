"""Make sure a tender has a readable PDF before it's analysed.

The daily fetch downloads only a capped number of PDFs (ingestion/fetchers/
runner.py), so most listed tenders have none. When someone analyses one, the
worker fetches it first, but only from a portal that serves bid documents
publicly (GeM does). For portals behind a login or CAPTCHA we never try to get
past that: the person attaches the PDF they downloaded themselves.

Runs inside the analysis task, before the agents start, so "download and read
the PDF" shows up as the first step of the analysis instead of an error.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import Embedder
from core.storage import ObjectStore
from db.models import Tender, TenderDocument
from db.models.enums import ParseStatus
from ingestion.fetchers.base import public_document_url
from ingestion.fetchers.http import AccessDeniedError, FetchError, PoliteHttpClient
from ingestion.fetchers.runner import download_document
from ingestion.parsing.ocr import OcrEngine
from ingestion.pipeline import ingest_document

log = logging.getLogger(__name__)

# Another worker may be reading the PDF already (a fetch run, or an upload).
WAIT_FOR_PARSE_S = 600
POLL_S = 3.0


class TenderNotReadyError(Exception):
    """Why the tender can't be analysed, in words for the person (shown on screen)."""


async def ensure_tender_pdf(
    sessions: async_sessionmaker[AsyncSession],
    tender_id: uuid.UUID,
    *,
    http: PoliteHttpClient,
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
    on_download: Callable[[], Awaitable[None]] | None = None,
    wait_s: float = WAIT_FOR_PARSE_S,
    poll_s: float = POLL_S,
) -> bool:
    """Return once the tender has a parsed PDF; True if this call downloaded it.

    Raises TenderNotReadyError if it can't get one.
    """
    waited = 0.0
    while True:
        tender, statuses = await _state(sessions, tender_id)
        if ParseStatus.PARSED in statuses:
            return False
        if statuses & {ParseStatus.PENDING, ParseStatus.PROCESSING}:
            if waited >= wait_s:
                raise TenderNotReadyError(
                    "The tender's PDF is taking too long to read. Check the worker and try again."
                )
            await asyncio.sleep(poll_s)
            waited += poll_s
            continue
        if ParseStatus.REJECTED in statuses:
            raise TenderNotReadyError(
                "The attached PDF doesn't look like a tender. Attach the tender document, "
                'or choose "Analyse anyway" if it is one.'
            )
        if statuses:  # every document failed to parse
            raise TenderNotReadyError(
                "The tender's PDF couldn't be read. Attach a text-based copy and analyse again."
            )
        break

    url = public_document_url(tender.source, tender.source_url, tender.raw_meta)
    if url is None:
        raise TenderNotReadyError(
            "This tender has no PDF yet, and its portal doesn't let us download it. "
            "Attach the tender document and analyse again."
        )
    if on_download is not None:
        await on_download()
    portal = tender.source.value.upper()
    try:
        doc_id = await download_document(http, sessions, store, tender_id, url)
    except AccessDeniedError as exc:
        # Login, CAPTCHA or robots.txt: never worked around.
        raise TenderNotReadyError(
            f"{portal} didn't allow the download ({exc}). Attach the tender PDF yourself."
        ) from exc
    except FetchError as exc:
        raise TenderNotReadyError(
            f"Couldn't download the tender PDF from {portal} ({exc}). "
            "Try again later, or attach the PDF yourself."
        ) from exc
    if doc_id is None:
        # Someone attached or fetched a document meanwhile: wait for that one.
        return await ensure_tender_pdf(
            sessions, tender_id, http=http, store=store, embedder=embedder, ocr=ocr,
            wait_s=wait_s, poll_s=poll_s,
        )  # fmt: skip

    result = await ingest_document(sessions, doc_id, store, embedder, ocr)
    if result.status is not ParseStatus.PARSED:
        raise TenderNotReadyError(
            "The tender's PDF was downloaded but couldn't be read. "
            "Attach a text-based copy and analyse again."
        )
    log.info("fetched %s for tender %s: %d chunks", url, tender_id, result.chunk_count)
    return True


async def _state(
    sessions: async_sessionmaker[AsyncSession], tender_id: uuid.UUID
) -> tuple[Tender, set[ParseStatus]]:
    async with sessions() as session:
        tender = await session.get(Tender, tender_id)
        if tender is None:
            raise TenderNotReadyError("The tender no longer exists.")
        statuses = set(
            await session.scalars(
                select(TenderDocument.parse_status).where(TenderDocument.tender_id == tender_id)
            )
        )
    return tender, statuses
