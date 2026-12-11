"""Upload endpoints with a fake queue and in-memory store."""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.main import create_app
from core.config import get_settings
from core.storage import InMemoryObjectStore, get_object_store
from core.tasks import FakeTaskQueue, get_task_queue
from db.session import get_session

Load = Callable[[str], bytes]


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


def _app(
    store: InMemoryObjectStore,
    queue: FakeTaskQueue,
    sessions: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncClient:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_task_queue] = lambda: queue
    if sessions is not None:

        async def _session() -> AsyncIterator[AsyncSession]:
            async with sessions() as s:
                yield s

        app.dependency_overrides[get_session] = _session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client(store: InMemoryObjectStore, queue: FakeTaskQueue) -> AsyncIterator[AsyncClient]:
    """No DB: for requests rejected before any query runs."""
    async with _app(store, queue) as c:
        yield c


@pytest.fixture
async def db_client(
    sessions: async_sessionmaker[AsyncSession], store: InMemoryObjectStore, queue: FakeTaskQueue
) -> AsyncIterator[AsyncClient]:
    async with _app(store, queue, sessions) as c:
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
