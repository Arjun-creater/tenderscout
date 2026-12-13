"""End-to-end ingestion against the test DB: fake embedder, fake OCR, in-memory store."""

import uuid
from collections.abc import Callable

import pymupdf
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import FakeEmbedder
from core.storage import InMemoryObjectStore, tender_document_key
from db.models import Company, Tender, TenderChunk, TenderDocument
from db.models.enums import ChunkKind, ParseStatus, TenderSource
from ingestion.parsing.ocr import FakeOcr
from ingestion.pipeline import DocumentNotFoundError, ingest_document

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]


async def _stored_doc(
    sessions: Sessions,
    store: InMemoryObjectStore,
    pdf: bytes,
    *,
    uploaded: bool = False,
    skip_check: bool = False,
) -> uuid.UUID:
    """A stored document. uploaded=True: a person uploaded it (so it is checked
    to look like a tender); otherwise it came from a portal."""
    tender_id, doc_id = uuid.uuid4(), uuid.uuid4()
    key = tender_document_key(tender_id, doc_id)
    await store.put(key, pdf)
    async with sessions() as s, s.begin():
        company_id = None
        if uploaded:
            company = Company(name="Uploader")
            s.add(company)
            await s.flush()
            company_id = company.id
        s.add(Tender(id=tender_id, source=TenderSource.MANUAL, source_ref=str(doc_id), title="t"))
        await s.flush()
        s.add(
            TenderDocument(
                id=doc_id,
                tender_id=tender_id,
                filename="t.pdf",
                file_key=key,
                sha256="0" * 64,
                uploaded_by_company_id=company_id,
                skip_tender_check=skip_check,
            )
        )
    return doc_id


def _resume_pdf() -> bytes:
    """A real PDF with a text layer that is plainly not a tender."""
    doc = pymupdf.open()  # type: ignore[no-untyped-call]  # pymupdf's no-arg overload is untyped
    page = doc.new_page()
    page.insert_textbox(
        pymupdf.Rect(56, 56, 540, 700),  # type: ignore[no-untyped-call]
        "Curriculum Vitae\n\nPriya Nair, Data Analyst\n\nExperience: 4 years of reporting "
        "and dashboards.\n\nEducation: M.Sc. Statistics.\n\nSkills: SQL, Excel, Python.",
        fontsize=11,
    )
    return bytes(doc.tobytes())  # type: ignore[no-untyped-call]


async def _chunks(sessions: Sessions, doc_id: uuid.UUID) -> list[TenderChunk]:
    async with sessions() as s:
        rows = await s.scalars(
            select(TenderChunk)
            .where(TenderChunk.tender_document_id == doc_id)
            .order_by(TenderChunk.chunk_index)
        )
        return list(rows)


async def test_ingest_text_pdf_stores_page_aware_embedded_chunks(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    doc_id = await _stored_doc(sessions, store, fixture_pdf("text_tender.pdf"))

    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    assert result.status is ParseStatus.PARSED
    assert result.page_count == 4
    chunks = await _chunks(sessions, doc_id)
    assert len(chunks) == result.chunk_count > 0
    assert all(c.embedding is not None and c.embedding_model == "fake-embedder" for c in chunks)
    assert all(1 <= c.page_start <= c.page_end <= 4 for c in chunks)

    async with sessions() as s:
        doc = await s.get_one(TenderDocument, doc_id)
        assert (doc.parse_status, doc.page_count, doc.ocr_page_count) == (ParseStatus.PARSED, 4, 0)

        # Retrieval sanity check: the turnover clause (page 2) ranks first.
        [query] = await embedder.embed(["minimum average annual turnover audited balance sheets"])
        best = await s.scalar(
            select(TenderChunk)
            .where(TenderChunk.tender_document_id == doc_id)
            .order_by(TenderChunk.embedding.cosine_distance(query))
            .limit(1)
        )
    assert best is not None
    assert "turnover" in best.text.lower()
    assert best.page_start <= 2 <= best.page_end


async def test_reingest_replaces_chunks_instead_of_duplicating(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    doc_id = await _stored_doc(sessions, store, fixture_pdf("text_tender.pdf"))
    first = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())
    second = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    assert first.chunk_count == second.chunk_count
    assert len(await _chunks(sessions, doc_id)) == first.chunk_count


async def test_tables_become_table_chunks(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    doc_id = await _stored_doc(sessions, store, fixture_pdf("table_tender.pdf"))
    await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    tables = [c for c in await _chunks(sessions, doc_id) if c.kind is ChunkKind.TABLE]
    assert [(t.page_start, t.text.splitlines()[0]) for t in tables] == [
        (1, "|S.No|Criterion|Requirement|"),
        (2, "|Item|Description|Qty|Unit|"),
    ]


async def test_scanned_page_is_ocrd_and_flagged(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    doc_id = await _stored_doc(sessions, store, fixture_pdf("scanned_tender.pdf"))
    ocr = FakeOcr("Three year onsite warranty. Payment within 30 days.")

    result = await ingest_document(sessions, doc_id, store, embedder, ocr)

    assert (result.ocr_page_count, ocr.calls) == (1, 1)
    chunks = await _chunks(sessions, doc_id)
    assert any(c.is_ocr and "warranty" in c.text for c in chunks)


async def test_corrupt_pdf_is_marked_failed_without_raising(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    doc_id = await _stored_doc(sessions, store, b"%PDF-1.7 garbage garbage")

    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    assert result.status is ParseStatus.FAILED
    assert embedder.calls == []  # never paid to embed a broken file
    async with sessions() as s:
        doc = await s.get_one(TenderDocument, doc_id)
        assert doc.parse_status is ParseStatus.FAILED
        assert doc.parse_error and "cannot open PDF" in doc.parse_error
        n = await s.scalar(select(func.count()).where(TenderChunk.tender_document_id == doc_id))
    assert n == 0


async def test_embedder_outage_propagates_so_the_task_can_retry(
    sessions: Sessions, store: InMemoryObjectStore, fixture_pdf: Callable[[str], bytes]
) -> None:
    class DownEmbedder(FakeEmbedder):
        async def embed(self, texts: list[str]) -> list[list[float]]:
            raise ConnectionError("embedder down")

    doc_id = await _stored_doc(sessions, store, fixture_pdf("text_tender.pdf"))
    with pytest.raises(ConnectionError):
        await ingest_document(sessions, doc_id, store, DownEmbedder(), FakeOcr())
    assert await _chunks(sessions, doc_id) == []


async def test_unknown_document_raises(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    with pytest.raises(DocumentNotFoundError):
        await ingest_document(sessions, uuid.uuid4(), store, embedder, FakeOcr())


# --- the tender check (Phase 12c) ------------------------------------------------------


async def test_uploaded_non_tender_is_rejected_before_embedding(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    doc_id = await _stored_doc(sessions, store, _resume_pdf(), uploaded=True)

    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    assert result.status is ParseStatus.REJECTED
    assert embedder.calls == []  # a stray PDF costs no embedding
    assert await _chunks(sessions, doc_id) == []
    async with sessions() as s:
        doc = await s.get_one(TenderDocument, doc_id)
    assert doc.parse_status is ParseStatus.REJECTED
    assert doc.page_count == 1
    assert doc.parse_error is not None
    assert "doesn't look like a tender" in doc.parse_error


async def test_analyse_anyway_skips_the_check(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    doc_id = await _stored_doc(sessions, store, _resume_pdf(), uploaded=True, skip_check=True)

    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())

    assert result.status is ParseStatus.PARSED
    assert result.chunk_count > 0


async def test_uploaded_real_tender_passes(
    sessions: Sessions,
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
    fixture_pdf: Callable[[str], bytes],
) -> None:
    doc_id = await _stored_doc(sessions, store, fixture_pdf("text_tender.pdf"), uploaded=True)
    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())
    assert result.status is ParseStatus.PARSED


async def test_portal_documents_are_not_checked(
    sessions: Sessions, store: InMemoryObjectStore, embedder: FakeEmbedder
) -> None:
    # No uploader: the PDF came from the portal itself, which is the official copy.
    doc_id = await _stored_doc(sessions, store, _resume_pdf())
    result = await ingest_document(sessions, doc_id, store, embedder, FakeOcr())
    assert result.status is ParseStatus.PARSED
