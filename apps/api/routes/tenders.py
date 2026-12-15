"""Manual tender upload: a first-class path, not a fallback.

Many tenders (state portals behind logins, PDFs received by email) can only
reach us this way, so it gets the same dedup and pipeline as fetched tenders.

An upload is private to the uploader's company (Tender.owner_company_id): only
they see it, analyse it or can delete it. Fetched tenders stay shared. Uploads
are checked to look like a tender before anything is embedded
(ingestion/tender_check.py), and capped per company per day.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.auth import (
    CurrentUser,
    Principal,
    current_user,
    daily_limit,
    visible_tender,
    visible_tenders,
)
from apps.api.presenters import PdfStatus, pdf_status
from core.config import get_settings
from core.storage import ObjectStore, get_object_store, tender_document_key
from core.tasks import TaskQueue, get_task_queue
from db.models import Analysis, AuditLog, Tender, TenderChunk, TenderDocument
from db.models.enums import ParseStatus, TenderDocKind, TenderSource, TenderStatus
from db.session import get_session
from ingestion.fetchers.base import public_document_url

# Logging in is enough to reach these routes; each one then checks the tender is
# visible to the user's company (public, or their own upload).
router = APIRouter(prefix="/tenders", tags=["tenders"], dependencies=[Depends(current_user)])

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
    uploaded_by: uuid.UUID,
) -> TenderDocument:
    doc_id = uuid.uuid4()
    key = tender_document_key(tender_id, doc_id)
    # Order matters: object -> row commit -> enqueue. The worker must find both
    # the row and the file; a crash in between leaves at worst an orphan object.
    await store.put(key, data)
    doc = TenderDocument(
        id=doc_id,
        tender_id=tender_id,
        kind=kind,
        filename=filename,
        file_key=key,
        sha256=sha,
        uploaded_by_company_id=uploaded_by,
    )
    session.add(doc)
    await session.commit()
    queue.enqueue_ingest(doc_id)
    return doc


async def _check_daily_limit(session: AsyncSession, user: Principal) -> None:
    """At most N uploads per company per rolling 24 hours (settings.max_uploads_per_day).

    Each upload costs OCR and embedding time, so this bounds what one account
    can make the worker do. Counted from tender_documents, so it needs no
    extra table and survives restarts.
    """
    limit = daily_limit(user, "uploads")  # tighter for the shared demo account
    since = datetime.now(UTC) - timedelta(days=1)
    count = await session.scalar(
        select(func.count()).where(
            TenderDocument.uploaded_by_company_id == user.company_id,
            TenderDocument.created_at >= since,
        )
    )
    if (count or 0) >= limit:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Your company has uploaded {limit} PDFs in the last 24 hours, the daily limit. "
            "Try again tomorrow.",
        )


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED, response_model=UploadResponse)
async def upload_tender(
    response: Response,
    file: UploadFile,
    title: str | None = Form(None),
    organization: str | None = Form(None),
    bid_deadline: datetime | None = Form(None),
    *,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
    queue: TaskQueue = Depends(get_task_queue),
) -> UploadResponse:
    """Upload a tender PDF. Returns 202 and processes it in the background.

    The tender is private to your company. It is keyed by the file's sha256
    and your company, so uploading the same PDF twice returns your existing
    tender (200, duplicate=true) instead of a copy; another company uploading
    the same file gets its own private copy.
    """
    data = await _read_pdf(file)
    sha = hashlib.sha256(data).hexdigest()
    filename = _filename(file)
    # Unique per (source, source_ref), so the company is part of the key.
    ref = f"{sha}:{user.company_id}"

    async def _existing() -> UploadResponse | None:
        row = (
            await session.execute(
                select(Tender.id, TenderDocument.id, TenderDocument.parse_status)
                .join(TenderDocument, TenderDocument.tender_id == Tender.id)
                .where(Tender.source == TenderSource.MANUAL, Tender.source_ref == ref)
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
    await _check_daily_limit(session, user)

    tender = Tender(
        id=uuid.uuid4(),
        source=TenderSource.MANUAL,
        source_ref=ref,
        owner_company_id=user.company_id,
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
        session, store, queue, tender.id, data, sha, filename, TenderDocKind.MAIN, user.company_id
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
    *,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
    queue: TaskQueue = Depends(get_task_queue),
) -> UploadResponse:
    """Attach a corrigendum / annexure / BoQ to a tender your company uploaded.

    Fetched tenders are shared by every company, so nobody can add files to
    one: a PDF attached there would be read by everyone's analyses, and could
    be the wrong tender. When a portal won't serve a tender's PDF, upload it
    as your own (private) tender instead.
    """
    tender = await visible_tender(session, tender_id, user)
    if tender.owner_company_id != user.company_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Shared tenders can't be changed. Upload the tender PDF as your own tender "
            "instead: only your company will see it.",
        )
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
    await _check_daily_limit(session, user)
    doc = await _store_document(
        session, store, queue, tender_id, data, sha, _filename(file), kind, user.company_id
    )
    return UploadResponse(
        tender_id=tender_id, document_id=doc.id, parse_status=doc.parse_status, duplicate=False
    )


@router.get("/{tender_id}/documents/{document_id}", response_model=DocumentStatus)
async def document_status(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> DocumentStatus:
    await visible_tender(session, tender_id, user)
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
    parse_error: str | None = Field(
        None, description="Why it failed or was rejected, in words for the uploader."
    )
    uploaded_by_you: bool = Field(
        False, description='Your company uploaded it, so you may "Analyse anyway" or delete it.'
    )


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
        description="none / available / processing / parsed / rejected / failed. "
        "Analysable when parsed, or available (the analysis downloads the PDF first)."
    )
    owned: bool = Field(
        False, description="Your company's private upload: only you see it, and you may delete it."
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
    t: Tender,
    user: Principal,
    docs: list[TenderDocument] | None = None,
    pdf: PdfStatus | None = None,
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
        owned=t.owner_company_id == user.company_id,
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
                parse_error=d.parse_error,
                uploaded_by_you=d.uploaded_by_company_id == user.company_id,
            )
            for d in sorted(docs or [], key=lambda d: d.created_at)
        ],
    )


@router.get("", response_model=list[TenderView])
async def search_tenders(
    q: Annotated[str, Query(max_length=200)] = "",
    tender_status: Annotated[TenderStatus | None, Query(alias="status")] = TenderStatus.OPEN,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    *,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> list[TenderView]:
    """Keyword search over the listing (title, organisation, category,
    location, reference): every word must appear somewhere. Matching, not
    this, is where semantic search happens."""
    haystack = func.concat_ws(
        " ", Tender.title, Tender.organization, Tender.category, Tender.location, Tender.source_ref
    )
    stmt = select(Tender).where(visible_tenders(user.company_id))
    if tender_status is not None:
        stmt = stmt.where(Tender.status == tender_status)
    if tender_status is TenderStatus.OPEN:
        # The nightly close_expired_tenders job marks these CLOSED; until it
        # runs, a bid that closed this afternoon must not look open.
        stmt = stmt.where(or_(Tender.bid_deadline.is_(None), Tender.bid_deadline >= func.now()))
    for word in q.split()[:10]:
        # Escape LIKE wildcards so "%" in a query is a literal character.
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(haystack.ilike(f"%{escaped}%", escape="\\"))
    stmt = stmt.order_by(Tender.bid_deadline.asc().nulls_last(), Tender.title).limit(limit)
    tenders = list(await session.scalars(stmt))
    ids = [t.id for t in tenders]
    pdfs = await pdf_statuses(session, ids)
    # Documents too (one query): the list shows why an upload was rejected and
    # offers "Analyse anyway" without opening each tender.
    docs: dict[uuid.UUID, list[TenderDocument]] = {t: [] for t in ids}
    if ids:
        for d in await session.scalars(
            select(TenderDocument).where(TenderDocument.tender_id.in_(ids))
        ):
            docs[d.tender_id].append(d)
    return [_tender_view(t, user, docs[t.id], pdf=pdfs[t.id]) for t in tenders]


@router.get("/{tender_id}", response_model=TenderView)
async def get_tender(
    tender_id: uuid.UUID, user: CurrentUser, session: AsyncSession = Depends(get_session)
) -> TenderView:
    tender = await visible_tender(session, tender_id, user)
    docs = list(
        await session.scalars(select(TenderDocument).where(TenderDocument.tender_id == tender_id))
    )
    return _tender_view(tender, user, docs)


@router.get("/{tender_id}/documents/{document_id}/file")
async def document_file(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
) -> Response:
    """The tender PDF, served inline so a browser opens it. Citations link
    here with `#page=N`, which PDF viewers jump to."""
    await visible_tender(session, tender_id, user)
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


# --- the uploader's controls -----------------------------------------------------------


async def _uploaded_document(
    session: AsyncSession, tender_id: uuid.UUID, document_id: uuid.UUID, user: Principal
) -> TenderDocument:
    """A document of a visible tender that the user's company uploaded, or 404."""
    await visible_tender(session, tender_id, user)
    doc = await session.get(TenderDocument, document_id, with_for_update=True)
    if doc is None or doc.tender_id != tender_id or doc.uploaded_by_company_id != user.company_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc


@router.post(
    "/{tender_id}/documents/{document_id}/analyse-anyway",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadResponse,
)
async def analyse_anyway(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    queue: TaskQueue = Depends(get_task_queue),
) -> UploadResponse:
    """Override the "doesn't look like a tender" check for a PDF you uploaded.

    The check is a heuristic, so the uploader has the last word. The document
    is read again, this time without the check.
    """
    doc = await _uploaded_document(session, tender_id, document_id, user)
    if doc.parse_status is not ParseStatus.REJECTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a rejected document can be overridden.")
    doc.skip_tender_check = True
    doc.parse_status = ParseStatus.PENDING
    doc.parse_error = None
    session.add(
        AuditLog(
            tool="tender.analyse_anyway",
            node="human_upload",
            input={"tender_id": str(tender_id), "document_id": str(document_id),
                   "company_id": str(user.company_id), "user_id": str(user.user_id)},
            output_summary="tender check overridden by the uploader",
        )
    )  # fmt: skip
    await session.commit()
    queue.enqueue_ingest(doc.id)
    return UploadResponse(
        tender_id=tender_id, document_id=doc.id, parse_status=doc.parse_status, duplicate=False
    )


@router.delete("/{tender_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    tender_id: uuid.UUID,
    document_id: uuid.UUID,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
) -> Response:
    """Remove a PDF you attached that was rejected or couldn't be read.

    Limited to those: a parsed document may already be cited by analyses
    (yours or, on a shared tender, other companies'). To remove everything of
    your own upload, delete the tender instead.
    """
    doc = await _uploaded_document(session, tender_id, document_id, user)
    if doc.parse_status not in (ParseStatus.REJECTED, ParseStatus.FAILED):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only a rejected or unreadable document can be removed. "
            "To remove your upload completely, delete the tender.",
        )
    key = doc.file_key
    # A SQL DELETE, not session.delete(): the database's ON DELETE CASCADE removes
    # the children, where the ORM would load them and try to null their keys.
    await session.execute(delete(TenderDocument).where(TenderDocument.id == doc.id))
    await session.commit()
    # After the commit: a crash in between leaves an orphan file, never a row
    # pointing at a missing file.
    await store.delete(key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{tender_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tender(
    tender_id: uuid.UUID,
    user: CurrentUser,
    session: AsyncSession = Depends(get_session),
    store: ObjectStore = Depends(get_object_store),
    queue: TaskQueue = Depends(get_task_queue),
) -> Response:
    """Delete a tender your company uploaded, with everything made from it:
    its PDFs, text chunks and embeddings, analyses, matches and flags.

    Fetched tenders are shared, so nobody can delete them (403). The audit log
    keeps its rows (with the analysis link cleared): it's the record of what
    the agents did, and it holds summaries, not the document.
    """
    tender = await visible_tender(session, tender_id, user)
    if tender.owner_company_id != user.company_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only tenders your company uploaded can be deleted."
        )
    keys = list(
        await session.scalars(
            select(TenderDocument.file_key).where(TenderDocument.tender_id == tender_id)
        )
    )
    threads = [
        t
        for t in await session.scalars(
            select(Analysis.thread_id).where(Analysis.tender_id == tender_id)
        )
        if t
    ]
    session.add(
        AuditLog(
            tool="tender.delete",
            node="human_upload",
            input={"tender_id": str(tender_id), "company_id": str(user.company_id),
                   "user_id": str(user.user_id), "documents": len(keys),
                   "analyses": len(threads)},
            output_summary="uploaded tender deleted by its owner",
        )
    )  # fmt: skip
    # Every child row goes with it through ON DELETE CASCADE foreign keys.
    await session.execute(delete(Tender).where(Tender.id == tender.id))
    await session.commit()
    for key in keys:
        await store.delete(key)
    if threads:
        # Checkpoints live in LangGraph's own schema; the worker owns that saver.
        queue.enqueue_forget_threads(threads)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
