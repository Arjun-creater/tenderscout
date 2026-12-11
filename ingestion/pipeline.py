"""Ingest one stored tender PDF: parse -> OCR -> chunk -> embed -> tender_chunks.

Plain async function with every dependency passed in (session factory, object
store, embedder, OCR engine), so tests run it directly with fakes, and the
Celery task is a thin wrapper that only adds retries.
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import get_settings
from core.embeddings import Embedder
from core.storage import ObjectStore
from db.models import TenderChunk, TenderDocument
from db.models.enums import ParseStatus
from ingestion.parsing.chunker import chunk_document
from ingestion.parsing.ocr import OcrEngine
from ingestion.parsing.pdf import PdfParseError, parse_pdf

log = logging.getLogger(__name__)


class DocumentNotFoundError(LookupError):
    pass


@dataclass
class IngestResult:
    document_id: uuid.UUID
    status: ParseStatus
    page_count: int = 0
    ocr_page_count: int = 0
    chunk_count: int = 0
    duration_ms: int = 0
    error: str | None = None


async def ingest_document(
    sessions: async_sessionmaker[AsyncSession],
    document_id: uuid.UUID,
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
) -> IngestResult:
    started = time.perf_counter()
    settings = get_settings()

    async with sessions() as session:
        doc = await session.get(TenderDocument, document_id)
        if doc is None:
            raise DocumentNotFoundError(str(document_id))
        doc.parse_status = ParseStatus.PROCESSING
        file_key, tender_id = doc.file_key, doc.tender_id
        await session.commit()

    try:
        data = await store.get(file_key)
        parsed = await asyncio.to_thread(parse_pdf, data, ocr)
        chunks = chunk_document(parsed, settings.chunk_target_tokens, settings.chunk_overlap_tokens)
        if not chunks:
            raise PdfParseError("no text could be extracted (empty PDF or OCR found nothing)")
    except PdfParseError as exc:
        # Bad input: retrying won't help, so record it and stop.
        await mark_failed(sessions, document_id, str(exc))
        return IngestResult(document_id, ParseStatus.FAILED, error=str(exc))

    # Embed before opening the write transaction: the slow network call
    # shouldn't hold row locks.
    vectors = await embedder.embed([c.text for c in chunks])

    async with sessions() as session, session.begin():
        # Delete-then-insert in one transaction makes the task idempotent: a retry
        # or re-ingest replaces the chunks instead of duplicating them.
        await session.execute(
            delete(TenderChunk).where(TenderChunk.tender_document_id == document_id)
        )
        session.add_all(
            TenderChunk(
                tender_document_id=document_id,
                tender_id=tender_id,
                chunk_index=c.index,
                page_start=c.page_start,
                page_end=c.page_end,
                text=c.text,
                token_count=c.token_count,
                is_ocr=c.is_ocr,
                kind=c.kind,
                embedding=v,
                embedding_model=embedder.model_name,
            )
            for c, v in zip(chunks, vectors, strict=True)
        )
        doc = await session.get_one(TenderDocument, document_id)
        doc.parse_status = ParseStatus.PARSED
        doc.parse_error = None
        doc.page_count = parsed.page_count
        doc.ocr_page_count = parsed.ocr_page_count

    result = IngestResult(
        document_id,
        ParseStatus.PARSED,
        page_count=parsed.page_count,
        ocr_page_count=parsed.ocr_page_count,
        chunk_count=len(chunks),
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    log.info("ingested document", extra={"result": result})
    return result


async def mark_failed(
    sessions: async_sessionmaker[AsyncSession], document_id: uuid.UUID, error: str
) -> None:
    async with sessions() as session, session.begin():
        doc = await session.get_one(TenderDocument, document_id)
        doc.parse_status = ParseStatus.FAILED
        doc.parse_error = error[:2000]
