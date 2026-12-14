"""Run a fetcher: upsert listings into `tenders`, download a capped number of
new documents to MinIO, and hand back their ids for ingestion.

Documents are capped per run on purpose. A daily GeM listing has thousands of
bids; downloading every PDF would be slow, costly to store, and impolite to the
portal. Tenders whose PDF wasn't fetched here are downloaded on demand, when
someone analyses one (ingestion/on_demand.py).
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import and_, case, func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.storage import ObjectStore, tender_document_key
from db.models import Tender, TenderDocument
from db.models.enums import TenderDocKind, TenderStatus
from ingestion.fetchers.base import TenderFetcher, TenderListing
from ingestion.fetchers.http import FetchError, PoliteHttpClient

log = logging.getLogger(__name__)

PDF_MAGIC = b"%PDF-"


@dataclass
class FetchStats:
    listings_seen: int = 0
    tenders_new: int = 0
    tenders_updated: int = 0
    documents_new: list[uuid.UUID] = field(default_factory=list)  # to enqueue for ingestion
    errors: list[str] = field(default_factory=list)
    stopped_early: bool = False  # a listing page failed; the rest waits for the next run


async def upsert_tender(session: AsyncSession, listing: TenderListing) -> tuple[uuid.UUID, bool]:
    """Insert or update on (source, source_ref). Returns (tender_id, was_inserted)."""
    values = listing.model_dump(
        include={
            "source", "source_ref", "title", "organization", "category", "location",
            "published_at", "bid_deadline", "value_estimate", "source_url",
        }
    )  # fmt: skip
    ins = insert(Tender).values(id=uuid.uuid4(), raw_meta=listing.raw, **values)
    updatable = {k: ins.excluded[k] for k in values if k not in ("source", "source_ref")}
    # A closed tender listed again with a later deadline (a corrigendum
    # extended it) is open again; any other status is kept as it is.
    status = case(
        (
            and_(Tender.status == TenderStatus.CLOSED, ins.excluded.bid_deadline > func.now()),
            TenderStatus.OPEN,
        ),
        else_=Tender.status,
    )
    stmt = ins.on_conflict_do_update(
        index_elements=["source", "source_ref"],
        set_={
            **updatable,
            "status": status,
            "raw_meta": ins.excluded.raw_meta,
            "updated_at": func.now(),
        },
    ).returning(
        Tender.id,
        # Postgres trick: xmax is 0 for a freshly inserted row and non-zero for a
        # row rewritten by ON CONFLICT DO UPDATE, so one round trip tells us which.
        (literal_column("xmax") == 0).label("inserted"),
    )
    row = (await session.execute(stmt)).one()
    return row.id, bool(row.inserted)


async def run_fetcher(
    fetcher: TenderFetcher,
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    max_pages: int,
    max_documents: int,
) -> FetchStats:
    stats = FetchStats()
    try:
        async for listing in fetcher.list_tenders(max_pages):
            stats.listings_seen += 1
            async with sessions() as session, session.begin():
                tender_id, inserted = await upsert_tender(session, listing)
            if inserted:
                stats.tenders_new += 1
            else:
                stats.tenders_updated += 1

            if len(stats.documents_new) >= max_documents:
                continue
            for url in listing.document_urls:
                try:
                    doc_id = await download_document(fetcher.http, sessions, store, tender_id, url)
                    if doc_id:
                        stats.documents_new.append(doc_id)
                except FetchError as exc:
                    # One bad document must not abort the whole run.
                    log.warning("document download failed: %s", exc)
                    stats.errors.append(str(exc))
    except FetchError as exc:
        # A listing page failed (the portal dropped the connection, or now wants
        # a login): stop paging, but keep what was already stored. Raising here
        # would lose `documents_new`, so the PDFs already downloaded would never
        # be queued for reading and would sit "pending" forever.
        log.warning("listing stopped early after %d listings: %s", stats.listings_seen, exc)
        stats.errors.append(f"listing stopped early: {exc}")
        stats.stopped_early = True
    return stats


async def download_document(
    http: PoliteHttpClient,
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    tender_id: uuid.UUID,
    url: str,
) -> uuid.UUID | None:
    """Download a tender's PDF to the object store and add its row (parse
    status pending). None if the tender already has a document."""
    async with sessions() as session:
        already = await session.scalar(
            select(TenderDocument.id).where(TenderDocument.tender_id == tender_id).limit(1)
        )
    if already:
        return None  # tender documents already fetched on an earlier run

    data = (await http.get(url)).content
    if not data:
        # GeM does this for a reverse auction's own link: 200, a PDF name, 0 bytes.
        raise FetchError(f"{url} returned an empty file")
    if not data.startswith(PDF_MAGIC):
        raise FetchError(f"{url} is not a PDF")
    sha = hashlib.sha256(data).hexdigest()
    doc_id = uuid.uuid4()
    key = tender_document_key(tender_id, doc_id)
    # Object first, row second: a worker never sees a row whose file is missing.
    await store.put(key, data)
    async with sessions() as session, session.begin():
        session.add(
            TenderDocument(
                id=doc_id,
                tender_id=tender_id,
                kind=TenderDocKind.MAIN,
                filename=url.rsplit("/", 1)[-1] + ".pdf",
                file_key=key,
                sha256=sha,
            )
        )
    return doc_id
