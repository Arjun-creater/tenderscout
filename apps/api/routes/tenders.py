"""Manual tender upload: a first-class path, not a fallback.

Many tenders (state portals behind logins, PDFs received by email) can only
reach us this way, so it gets the same dedup and pipeline as fetched tenders.
"""

import hashlib
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.presenters import PdfStatus, pdf_status
from core.config import get_settings
from core.storage import ObjectStore, get_object_store, tender_document_key
from core.tasks import TaskQueue, get_task_queue
from db.models import Tender, TenderChunk, TenderDocument
from db.models.enums import ParseStatus, TenderDocKind, TenderSource, TenderStatus
from db.session import get_session
from ingestion.fetchers.base import public_document_url

router = APIRouter(prefix="/tenders", tags=["tenders"])

PDF_MAGIC = b"%PDF-"
READ_CHUNK = 1024 * 1024


class UploadResponse(BaseModel):
    tender_id: uuid.UUID
    document_id: uuid.UUID
    parse_status: ParseStatus
    duplicate: bool


class DocumentStatus(BaseModel):
    document_id: uuid.UUID
    tender_id: uuid.UUID
    kind: TenderDocKind
    filename: str
    parse_status: ParseStatus
    parse_error: str | None
    page_count: int | None
    ocr_page_count: int | None
    chunk_count: int


async def _read_pdf(file: UploadFile) -> bytes:
    """Read the upload with a hard size cap and check it really is a PDF.

    The check uses the file's magic bytes, not its name or Content-Type, which
    the client controls.
    """
    limit = get_settings().max_upload_mb * 1024 * 1024
    buf = bytearray()
    while chunk := await file.read(READ_CHUNK):
        buf.extend(chunk)
        if len(buf) > limit:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"file exceeds {get_settings().max_upload_mb} MB",
            )
    if not buf.startswith(PDF_MAGIC):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "file is not a PDF")
    return bytes(buf)


def _filename(file: UploadFile) -> str:
    # Keep only the base name: clients may send paths like "C:\\tenders\\bid.pdf".
    name = PurePath((file.filename or "upload.pdf").replace("\\", "/")).name
    return name[:500] or "upload.pdf"


async def _store_document(
    session: AsyncSession,
    store: ObjectStore,
    queue: TaskQueue,
    tender_id: uuid.UUID,
    data: bytes,
    sha: str,
    filename: str,
    kind: TenderDocKind,
) -> TenderDocument:
    doc_id = uuid.uuid4()
    key = tender_document_key(tender_id, doc_id)
    # Order matters: object -> row commit -> enqueue. The worker must find both
    # the row and the file; a crash in between leaves at worst an orphan object.
    await store.put(key, data)
    doc = TenderDocument(
        id=doc_id, tender_id=tender_id, kind=kind, filename=filename, file_key=key, sha256=sha
    )
    session.add(doc)
    await session.commit()
    queue.enqueue_ingest(doc_id)
    return doc


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED, response_model=UploadResponse)
async def upload_tender(
    response: Response,
    file: UploadFile,
    title: str | None = Form(None),
    organization: str | None = Form(None),
    bid_deadline: datetime | None = Form(None),
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
    queue: TaskQueue = Depends(get_task_queue),
) -> UploadResponse:
    """Upload a tender PDF. Returns 202 and processes it in the background.

    Manual tenders are keyed by the file's sha256, so uploading the same PDF
    twice returns the existing tender (200, duplicate=true) instead of a copy.
    """
    data = await _read_pdf(file)
    sha = hashlib.sha256(data).hexdigest()
    filename = _filename(file)

    async def _existing() -> UploadResponse | None:
        row = (
            await session.execute(
                select(Tender.id, TenderDocument.id, TenderDocument.parse_status)
                .join(TenderDocument, TenderDocument.tender_id == Tender.id)
                .where(Tender.source == TenderSource.MANUAL, Tender.source_ref == sha)
                .order_by(TenderDocument.created_at)
                .limit(1)
            )
        ).first()
        if row is None:
            return None
        response.status_code = status.HTTP_200_OK
        return UploadResponse(
            tender_id=row[0], document_id=row[1], parse_status=row[2], duplicate=True
        )

    if existing := await _existing():
        return existing

    tender = Tender(
        id=uuid.uuid4(),
        source=TenderSource.MANUAL,
        source_ref=sha,
        title=title or PurePath(filename).stem,
        organization=organization,
        bid_deadline=bid_deadline,
    )
    session.add(tender)
    try:
        await session.flush()
    except IntegrityError:
        # Two identical uploads raced; the other one won. Return its tender.
        await session.rollback()
        if existing := await _existing():
            return existing
        raise
    doc = await _store_document(
        session, store, queue, tender.id, data, sha, filename, TenderDocKind.MAIN
    )
    return UploadResponse(
        tender_id=tender.id, document_id=doc.id, parse_status=doc.parse_status, duplicate=False
    )


@router.post(
    "/{tender_id}/documents", status_code=status.HTTP_202_ACCEPTED, response_model=UploadResponse
)
async def add_document(
    tender_id: uuid.UUID,
    response: Response,
    file: UploadFile,
    kind: TenderDocKind = Form(TenderDocKind.CORRIGENDUM),
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
    queue: TaskQueue = Depends(get_task_queue),
) -> UploadResponse:
    """Attach a corrigendum / annexure / BoQ to an existing tender."""
    if await session.get(Tender, tender_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tender not found")
    data = await _read_pdf(file)
    sha = hashlib.sha256(data).hexdigest()

    dup = (
        await session.scalars(
            select(TenderDocument).where(
                TenderDocument.tender_id == tender_id, TenderDocument.sha256 == sha
            )
        )
    ).first()
    if dup:
        response.status_code = status.HTTP_200_OK
        return UploadResponse(
            tender_id=tender_id, document_id=dup.id, parse_status=dup.parse_status, duplicate=True
        )
    doc = await _store_document(session, store, queue, tender_id, data, sha, _filename(file), kind)
    return UploadResponse(
        tender_id=tender_id, document_id=doc.id, parse_status=doc.parse_status, duplicate=False
    )


@router.get("/{tender_id}/documents/{document_id}", response_model=DocumentStatus)
async def document_status(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> DocumentStatus:
    doc = await session.get(TenderDocument, document_id)
    if doc is None or doc.tender_id != tender_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    chunk_count = await session.scalar(
        select(func.count()).where(TenderChunk.tender_document_id == document_id)
    )
    return DocumentStatus(
        document_id=doc.id,
        tender_id=doc.tender_id,
        kind=doc.kind,
        filename=doc.filename,
        parse_status=doc.parse_status,
        parse_error=doc.parse_error,
        page_count=doc.page_count,
        ocr_page_count=doc.ocr_page_count,
        chunk_count=chunk_count or 0,
    )


# --- reading tenders (the web app) -----------------------------------------------------


class TenderDocumentView(BaseModel):
    id: uuid.UUID
    kind: TenderDocKind
    filename: str
    page_count: int | None
    ocr_page_count: int | None
    parse_status: ParseStatus


class TenderView(BaseModel):
    id: uuid.UUID
    source: TenderSource
    source_ref: str
    source_url: str | None
    title: str
    organization: str | None
    category: str | None
    location: str | None
    value_estimate: Decimal | None
    emd_amount: Decimal | None
    published_at: datetime | None
    bid_deadline: datetime | None
    status: TenderStatus
    pdf_status: PdfStatus = Field(
        description="none / available / processing / parsed / failed. "
        "Analysable when parsed, or available (the analysis downloads the PDF first)."
    )
    documents: list[TenderDocumentView] = []


async def pdf_statuses(
    session: AsyncSession, tender_ids: list[uuid.UUID]
) -> dict[uuid.UUID, PdfStatus]:
    """PDF state of many tenders in two queries, however many tenders (list pages)."""
    if not tender_ids:
        return {}
    found: dict[uuid.UUID, list[ParseStatus]] = {t: [] for t in tender_ids}
    rows = await session.execute(
        select(TenderDocument.tender_id, TenderDocument.parse_status).where(
            TenderDocument.tender_id.in_(tender_ids)
        )
    )
    for tender_id, parse in rows:
        found[tender_id].append(parse)
    links = await session.execute(
        select(Tender.id, Tender.source, Tender.source_url).where(Tender.id.in_(tender_ids))
    )
    downloadable = {tid: public_document_url(src, url) is not None for tid, src, url in links}
    return {t: pdf_status(found[t], downloadable.get(t, False)) for t in tender_ids}


def _tender_view(
    t: Tender, docs: list[TenderDocument] | None = None, pdf: PdfStatus | None = None
) -> TenderView:
    return TenderView(
        id=t.id,
        source=t.source,
        source_ref=t.source_ref,
        source_url=t.source_url,
        title=t.title,
        organization=t.organization,
        category=t.category,
        location=t.location,
        value_estimate=t.value_estimate,
        emd_amount=t.emd_amount,
        published_at=t.published_at,
        bid_deadline=t.bid_deadline,
        status=t.status,
        pdf_status=pdf
        if pdf is not None
        else pdf_status(
            [d.parse_status for d in docs or []],
            public_document_url(t.source, t.source_url) is not None,
        ),
        documents=[
            TenderDocumentView(
                id=d.id,
                kind=d.kind,
                filename=d.filename,
                page_count=d.page_count,
                ocr_page_count=d.ocr_page_count,
                parse_status=d.parse_status,
            )
            for d in sorted(docs or [], key=lambda d: d.created_at)
        ],
    )


@router.get("", response_model=list[TenderView])
async def search_tenders(
    q: Annotated[str, Query(max_length=200)] = "",
    tender_status: Annotated[TenderStatus | None, Query(alias="status")] = TenderStatus.OPEN,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    session: AsyncSession = Depends(get_session),
) -> list[TenderView]:
    """Keyword search over the listing (title, organisation, category,
    location, reference): every word must appear somewhere. Matching, not
    this, is where semantic search happens."""
    haystack = func.concat_ws(
        " ", Tender.title, Tender.organization, Tender.category, Tender.location, Tender.source_ref
    )
    stmt = select(Tender)
    if tender_status is not None:
        stmt = stmt.where(Tender.status == tender_status)
    for word in q.split()[:10]:
        # Escape LIKE wildcards so "%" in a query is a literal character.
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(haystack.ilike(f"%{escaped}%", escape="\\"))
    stmt = stmt.order_by(Tender.bid_deadline.asc().nulls_last(), Tender.title).limit(limit)
    tenders = list(await session.scalars(stmt))
    pdfs = await pdf_statuses(session, [t.id for t in tenders])
    return [_tender_view(t, pdf=pdfs[t.id]) for t in tenders]


@router.get("/{tender_id}", response_model=TenderView)
async def get_tender(
    tender_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> TenderView:
    tender = await session.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tender not found")
    docs = list(
        await session.scalars(select(TenderDocument).where(TenderDocument.tender_id == tender_id))
    )
    return _tender_view(tender, docs)


@router.get("/{tender_id}/documents/{document_id}/file")
async def document_file(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
) -> Response:
    """The tender PDF, served inline so a browser opens it. Citations link
    here with `#page=N`, which PDF viewers jump to."""
    doc = await session.get(TenderDocument, document_id)
    if doc is None or doc.tender_id != tender_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    if not await store.exists(doc.file_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the PDF for this document is not stored")
    safe_name = doc.filename.replace('"', "").replace("\r", "").replace("\n", "")
    return Response(
        await store.get(doc.file_key),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
