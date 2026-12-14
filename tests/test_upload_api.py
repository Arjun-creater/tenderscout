"""Upload endpoints with a fake queue and in-memory store.

Requests act as a user of a real company (uploads are owned by one); a second
client, `other_client`, is a different company, for the privacy tests.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.auth import Principal, current_user
from apps.api.main import create_app
from core.config import get_settings
from core.storage import InMemoryObjectStore, get_object_store
from core.tasks import FakeTaskQueue, get_task_queue
from db.models import Analysis, AuditLog, Company, Tender, TenderChunk, TenderDocument
from db.models.enums import AnalysisStatus, ParseStatus, TenderSource
from db.session import get_session, get_sessions
from tests.api_auth import log_in_as_demo

Load = Callable[[str], bytes]
Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


def _app(
    store: InMemoryObjectStore,
    queue: FakeTaskQueue,
    sessions: Sessions | None = None,
    company_id: uuid.UUID | None = None,
) -> AsyncClient:
    app = create_app()
    if company_id is None:
        log_in_as_demo(app, sessions)
    else:
        me = Principal(user_id=uuid.uuid4(), company_id=company_id)
        app.dependency_overrides[current_user] = lambda: me
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_task_queue] = lambda: queue
    if sessions is not None:

        async def _session() -> AsyncIterator[AsyncSession]:
            async with sessions() as s:
                yield s

        app.dependency_overrides[get_session] = _session
        app.dependency_overrides[get_sessions] = lambda: sessions
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _company(sessions: Sessions, name: str) -> uuid.UUID:
    async with sessions() as s, s.begin():
        company = Company(name=name)
        s.add(company)
        await s.flush()
        return company.id


@pytest.fixture
async def client(store: InMemoryObjectStore, queue: FakeTaskQueue) -> AsyncIterator[AsyncClient]:
    """No DB: for requests rejected before any query runs."""
    async with _app(store, queue) as c:
        yield c


@pytest.fixture
async def my_company(sessions: Sessions) -> uuid.UUID:
    return await _company(sessions, "Uploader Pvt Ltd")


@pytest.fixture
async def db_client(
    sessions: Sessions, store: InMemoryObjectStore, queue: FakeTaskQueue, my_company: uuid.UUID
) -> AsyncIterator[AsyncClient]:
    async with _app(store, queue, sessions, my_company) as c:
        yield c


@pytest.fixture
async def other_client(
    sessions: Sessions, store: InMemoryObjectStore, queue: FakeTaskQueue
) -> AsyncIterator[AsyncClient]:
    other = await _company(sessions, "Someone Else & Co")
    async with _app(store, queue, sessions, other) as c:
        yield c


def _pdf(name: str, data: bytes) -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, data, "application/pdf")}


async def test_rejects_non_pdf_by_content_not_name(client: AsyncClient) -> None:
    r = await client.post("/tenders/upload", files=_pdf("tender.pdf", b"MZ\x90\x00 not a pdf"))
    assert r.status_code == 415


async def test_rejects_oversized_upload(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    big = b"%PDF-1.7\n" + b"0" * (1024 * 1024 + 1)
    r = await client.post("/tenders/upload", files=_pdf("big.pdf", big))
    assert r.status_code == 413


@pytest.mark.db
async def test_upload_stores_file_and_queues_ingestion(
    db_client: AsyncClient,
    store: InMemoryObjectStore,
    queue: FakeTaskQueue,
    fixture_pdf: Load,
) -> None:
    pdf = fixture_pdf("text_tender.pdf")
    r = await db_client.post(
        "/tenders/upload",
        files=_pdf("C:\\Users\\me\\Desktop Computers Bid.pdf", pdf),
        data={"organization": "District Office", "bid_deadline": "2026-12-30T11:00:00+05:30"},
    )

    assert r.status_code == 202, r.text
    body = r.json()
    assert body["duplicate"] is False
    assert body["parse_status"] == "pending"
    doc_id = uuid.UUID(body["document_id"])
    assert queue.ingested == [doc_id]
    assert store.objects[f"tenders/{body['tender_id']}/{doc_id}.pdf"] == pdf

    status = await db_client.get(f"/tenders/{body['tender_id']}/documents/{doc_id}")
    assert status.status_code == 200
    # Path stripped from the client's filename.
    assert status.json()["filename"] == "Desktop Computers Bid.pdf"
    assert status.json()["chunk_count"] == 0


@pytest.mark.db
async def test_same_pdf_twice_returns_existing_tender(
    db_client: AsyncClient, queue: FakeTaskQueue, fixture_pdf: Load
) -> None:
    pdf = fixture_pdf("text_tender.pdf")
    first = (await db_client.post("/tenders/upload", files=_pdf("a.pdf", pdf))).json()
    second = await db_client.post("/tenders/upload", files=_pdf("renamed.pdf", pdf))

    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["tender_id"] == first["tender_id"]
    assert second.json()["document_id"] == first["document_id"]
    assert len(queue.ingested) == 1  # not processed twice


@pytest.mark.db
async def test_add_corrigendum_to_existing_tender(
    db_client: AsyncClient, queue: FakeTaskQueue, fixture_pdf: Load
) -> None:
    tender = (
        await db_client.post("/tenders/upload", files=_pdf("a.pdf", fixture_pdf("text_tender.pdf")))
    ).json()

    r = await db_client.post(
        f"/tenders/{tender['tender_id']}/documents",
        files=_pdf("corr1.pdf", fixture_pdf("table_tender.pdf")),
        data={"kind": "corrigendum"},
    )
    assert r.status_code == 202
    assert len(queue.ingested) == 2

    status = await db_client.get(
        f"/tenders/{tender['tender_id']}/documents/{r.json()['document_id']}"
    )
    assert status.json()["kind"] == "corrigendum"


@pytest.mark.db
async def test_document_for_unknown_tender_is_404(
    db_client: AsyncClient, fixture_pdf: Load
) -> None:
    r = await db_client.post(
        f"/tenders/{uuid.uuid4()}/documents", files=_pdf("x.pdf", fixture_pdf("text_tender.pdf"))
    )
    assert r.status_code == 404


# --- Phase 12c: private uploads, the daily limit, the uploader's controls -------------


def _variant(pdf: bytes, n: int) -> bytes:
    """A different file (different sha256) that is still a PDF by its magic bytes."""
    return pdf + f"\n% variant {n}\n".encode()


async def _upload(c: AsyncClient, pdf: bytes, name: str = "t.pdf") -> dict[str, Any]:
    r = await c.post("/tenders/upload", files=_pdf(name, pdf))
    assert r.status_code in (200, 202), r.text
    body: dict[str, Any] = r.json()
    return body


async def _set_status(
    sessions: Sessions, doc_id: str, status: ParseStatus, error: str | None = None
) -> None:
    async with sessions() as s, s.begin():
        doc = await s.get_one(TenderDocument, uuid.UUID(doc_id))
        doc.parse_status = status
        doc.parse_error = error


@pytest.mark.db
async def test_upload_is_private_to_the_uploading_company(
    db_client: AsyncClient,
    other_client: AsyncClient,
    sessions: Sessions,
    my_company: uuid.UUID,
    fixture_pdf: Load,
) -> None:
    up = await _upload(db_client, fixture_pdf("text_tender.pdf"))
    tid, did = up["tender_id"], up["document_id"]

    async with sessions() as s:
        tender = await s.get_one(Tender, uuid.UUID(tid))
        doc = await s.get_one(TenderDocument, uuid.UUID(did))
    assert tender.owner_company_id == my_company
    assert doc.uploaded_by_company_id == my_company

    mine = await db_client.get(f"/tenders/{tid}")
    assert mine.status_code == 200
    assert mine.json()["owned"] is True
    assert mine.json()["documents"][0]["uploaded_by_you"] is True
    assert tid in [t["id"] for t in (await db_client.get("/tenders")).json()]

    # To anyone else it doesn't exist: 404 everywhere, never 403 (no probing).
    for path in (
        f"/tenders/{tid}",
        f"/tenders/{tid}/documents/{did}",
        f"/tenders/{tid}/documents/{did}/file",
    ):
        assert (await other_client.get(path)).status_code == 404, path
    assert tid not in [t["id"] for t in (await other_client.get("/tenders")).json()]
    attach = await other_client.post(
        f"/tenders/{tid}/documents", files=_pdf("c.pdf", fixture_pdf("corrigendum_1.pdf"))
    )
    assert attach.status_code == 404
    assert (await other_client.delete(f"/tenders/{tid}")).status_code == 404


@pytest.mark.db
async def test_someone_elses_upload_cannot_be_analysed(
    other_client: AsyncClient, db_client: AsyncClient, sessions: Sessions, fixture_pdf: Load
) -> None:
    up = await _upload(db_client, fixture_pdf("text_tender.pdf"))
    await _set_status(sessions, up["document_id"], ParseStatus.PARSED)
    async with sessions() as s:
        other_company = await s.scalar(select(Company.id).where(Company.name.like("Someone%")))

    r = await other_client.post(
        "/analyses", json={"tender_id": up["tender_id"], "company_id": str(other_company)}
    )
    assert r.status_code == 404


@pytest.mark.db
async def test_same_pdf_from_two_companies_gives_each_their_own_copy(
    db_client: AsyncClient, other_client: AsyncClient, fixture_pdf: Load
) -> None:
    pdf = fixture_pdf("text_tender.pdf")
    mine = await _upload(db_client, pdf)
    theirs = await _upload(other_client, pdf)

    assert theirs["duplicate"] is False
    assert theirs["tender_id"] != mine["tender_id"]


@pytest.mark.db
async def test_daily_upload_limit(
    db_client: AsyncClient,
    queue: FakeTaskQueue,
    fixture_pdf: Load,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "max_uploads_per_day", 2)
    pdf = fixture_pdf("text_tender.pdf")
    first = await _upload(db_client, _variant(pdf, 1))
    await _upload(db_client, _variant(pdf, 2))

    third = await db_client.post("/tenders/upload", files=_pdf("3.pdf", _variant(pdf, 3)))
    assert third.status_code == 429
    assert "daily limit" in third.json()["detail"]
    attach = await db_client.post(
        f"/tenders/{first['tender_id']}/documents", files=_pdf("c.pdf", _variant(pdf, 4))
    )
    assert attach.status_code == 429
    # A re-upload of a file you already have costs nothing, so it isn't counted.
    again = await db_client.post("/tenders/upload", files=_pdf("1.pdf", _variant(pdf, 1)))
    assert again.status_code == 200
    assert len(queue.ingested) == 2


@pytest.mark.db
async def test_rejected_upload_shows_why_and_can_be_analysed_anyway(
    db_client: AsyncClient,
    other_client: AsyncClient,
    sessions: Sessions,
    queue: FakeTaskQueue,
    fixture_pdf: Load,
) -> None:
    up = await _upload(db_client, fixture_pdf("text_tender.pdf"))
    tid, did = up["tender_id"], up["document_id"]
    anyway = f"/tenders/{tid}/documents/{did}/analyse-anyway"

    # Only a rejected document can be overridden.
    assert (await db_client.post(anyway)).status_code == 409

    await _set_status(sessions, did, ParseStatus.REJECTED, "This doesn't look like a tender.")
    view = (await db_client.get(f"/tenders/{tid}")).json()
    assert view["pdf_status"] == "rejected"
    assert view["documents"][0]["parse_error"] == "This doesn't look like a tender."

    started = await db_client.post(
        "/analyses", json={"tender_id": tid, "company_id": str(await _owner(sessions, tid))}
    )
    assert started.status_code == 409
    assert "Analyse anyway" in started.json()["detail"]

    assert (await other_client.post(anyway)).status_code == 404
    r = await db_client.post(anyway)
    assert r.status_code == 202
    assert r.json()["parse_status"] == "pending"
    assert queue.ingested[-1] == uuid.UUID(did)
    async with sessions() as s:
        doc = await s.get_one(TenderDocument, uuid.UUID(did))
        audit = await s.scalar(select(AuditLog).where(AuditLog.tool == "tender.analyse_anyway"))
    assert doc.skip_tender_check is True
    assert doc.parse_error is None
    assert audit is not None


async def _owner(sessions: Sessions, tender_id: str) -> uuid.UUID:
    async with sessions() as s:
        owner = (await s.get_one(Tender, uuid.UUID(tender_id))).owner_company_id
    assert owner is not None
    return owner


@pytest.mark.db
async def test_delete_a_rejected_attachment(
    db_client: AsyncClient,
    sessions: Sessions,
    store: InMemoryObjectStore,
    fixture_pdf: Load,
) -> None:
    up = await _upload(db_client, fixture_pdf("text_tender.pdf"))
    tid, main_id = up["tender_id"], up["document_id"]
    att = (
        await db_client.post(
            f"/tenders/{tid}/documents", files=_pdf("c.pdf", fixture_pdf("corrigendum_1.pdf"))
        )
    ).json()

    # A readable (or still pending) document may be cited: not removable on its own.
    assert (await db_client.delete(f"/tenders/{tid}/documents/{main_id}")).status_code == 409

    await _set_status(sessions, att["document_id"], ParseStatus.REJECTED, "not a corrigendum")
    r = await db_client.delete(f"/tenders/{tid}/documents/{att['document_id']}")
    assert r.status_code == 204
    assert f"tenders/{tid}/{att['document_id']}.pdf" not in store.objects
    assert f"tenders/{tid}/{main_id}.pdf" in store.objects
    async with sessions() as s:
        assert await s.get(TenderDocument, uuid.UUID(att["document_id"])) is None


@pytest.mark.db
async def test_delete_my_upload_removes_everything_made_from_it(
    db_client: AsyncClient,
    sessions: Sessions,
    store: InMemoryObjectStore,
    queue: FakeTaskQueue,
    my_company: uuid.UUID,
    fixture_pdf: Load,
) -> None:
    up = await _upload(db_client, fixture_pdf("text_tender.pdf"))
    tid, did = uuid.UUID(up["tender_id"]), uuid.UUID(up["document_id"])
    async with sessions() as s, s.begin():
        s.add(
            TenderChunk(
                tender_document_id=did, tender_id=tid, chunk_index=0, page_start=1,
                page_end=1, text="clause", token_count=1,
            )
        )  # fmt: skip
        s.add(
            Analysis(
                company_id=my_company, tender_id=tid, status=AnalysisStatus.COMPLETED,
                thread_id="thread-of-deleted-tender", model_name="fake", prompt_version="v1",
            )
        )  # fmt: skip

    r = await db_client.delete(f"/tenders/{tid}")

    assert r.status_code == 204
    assert not [k for k in store.objects if k.startswith(f"tenders/{tid}/")]
    assert queue.forgotten == ["thread-of-deleted-tender"]
    async with sessions() as s:
        assert await s.get(Tender, tid) is None
        for model in (TenderDocument, TenderChunk, Analysis):
            left = await s.scalar(
                select(func.count()).select_from(model).where(model.tender_id == tid)
            )
            assert left == 0, model
        audit = await s.scalar(select(AuditLog).where(AuditLog.tool == "tender.delete"))
    assert audit is not None
    assert audit.input["analyses"] == 1
    assert (await db_client.get(f"/tenders/{tid}")).status_code == 404


@pytest.mark.db
async def test_fetched_tenders_cannot_be_deleted(
    db_client: AsyncClient, sessions: Sessions
) -> None:
    async with sessions() as s, s.begin():
        tender = Tender(source=TenderSource.GEM, source_ref="GEM/2026/B/1", title="Shared")
        s.add(tender)
        await s.flush()
        tid = tender.id

    view = (await db_client.get(f"/tenders/{tid}")).json()
    assert view["owned"] is False
    assert (await db_client.delete(f"/tenders/{tid}")).status_code == 403


@pytest.mark.db
async def test_nobody_can_attach_a_pdf_to_a_shared_tender(
    db_client: AsyncClient,
    sessions: Sessions,
    store: InMemoryObjectStore,
    queue: FakeTaskQueue,
    fixture_pdf: Load,
) -> None:
    # A file on a fetched tender would be read by every company's analyses
    # (and could be the wrong tender), so the only route is a private upload.
    async with sessions() as s, s.begin():
        tender = Tender(source=TenderSource.GEM, source_ref="GEM/2026/B/2", title="Shared")
        s.add(tender)
        await s.flush()
        tid = tender.id

    r = await db_client.post(
        f"/tenders/{tid}/documents",
        files=_pdf("main.pdf", fixture_pdf("text_tender.pdf")),
        data={"kind": "main"},
    )

    assert r.status_code == 403
    assert "Upload the tender PDF as your own tender" in r.json()["detail"]
    assert store.objects == {}
    assert queue.ingested == []
    async with sessions() as s:
        count = await s.scalar(
            select(func.count()).select_from(TenderDocument).where(TenderDocument.tender_id == tid)
        )
    assert count == 0
