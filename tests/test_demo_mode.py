"""Demo mode: one shared account for anyone trying the site, that one visitor
can't spoil for the next (apps/api/auth.py, apps/worker/tasks/demo.py)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.runner import create_analysis
from apps.api import accounts
from apps.api.auth import Principal, daily_limit
from apps.api.main import create_app
from apps.worker.tasks.demo import clean_demo
from core.config import get_settings
from core.storage import InMemoryObjectStore
from db.models import Analysis, Company, Tender, TenderDocument
from db.models.enums import AnalysisStatus, TenderSource
from db.session import get_sessions

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def api(sessions: Sessions) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_sessions] = lambda: sessions
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def demo_account(
    sessions: Sessions, demo: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> uuid.UUID:
    """DEMO_EMAIL pointed at a login for the seeded demo company. Its id."""
    email = f"demo-{uuid.uuid4().hex[:6]}@tenderscout.test"
    async with sessions() as s:
        company = await s.get(Company, demo["company"])
        assert company is not None
        await accounts.add_user(
            s, email=email, password="tender-2026", full_name="Demo", company=company
        )
        await s.commit()
    monkeypatch.setattr(get_settings(), "demo_email", email)
    return company.id


async def demo_token(api: AsyncClient) -> dict[str, str]:
    r = await api.post("/auth/demo")
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


async def test_no_demo_unless_it_is_set_up(api: AsyncClient) -> None:
    assert get_settings().demo_email is None
    r = await api.post("/auth/demo")
    assert r.status_code == 404
    assert "demo isn't available" in r.json()["detail"]


async def test_try_the_demo_logs_in_without_a_password(
    api: AsyncClient, demo_account: uuid.UUID
) -> None:
    r = await api.post("/auth/demo")
    assert r.status_code == 200
    assert r.json()["remember"] is False  # a short session, never 30 days
    me = (await api.get("/auth/me", headers=await demo_token(api))).json()
    assert me["is_demo"] is True
    assert me["company_id"] == str(demo_account)


async def test_demo_profile_and_matching_are_read_only(
    api: AsyncClient, demo_account: uuid.UUID
) -> None:
    h = await demo_token(api)
    company = f"/companies/{demo_account}"
    assert (await api.get(company, headers=h)).status_code == 200  # looking is fine
    patch = await api.patch(company, headers=h, json={"name": "Spoiled for everyone"})
    assert patch.status_code == 403
    assert "shared demo account" in patch.json()["detail"]
    project = {"title": "Desktops", "client_name": "X", "client_type": "psu", "value": "100"}
    assert (await api.post(f"{company}/projects", headers=h, json=project)).status_code == 403
    run = await api.post("/matching/runs", headers=h, json={"company_id": str(demo_account)})
    assert run.status_code == 403


async def test_demo_password_cant_be_reset(sessions: Sessions, demo_account: uuid.UUID) -> None:
    demo_email = get_settings().demo_email
    assert demo_email is not None
    async with sessions() as s:
        # No reset email for the shared account: nobody can lock the others out.
        assert await accounts.start_reset(s, demo_email) is None


def test_demo_gets_tighter_daily_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    visitor = Principal(user_id=uuid.uuid4(), company_id=uuid.uuid4(), is_demo=True)
    member = Principal(user_id=uuid.uuid4(), company_id=uuid.uuid4())
    s = get_settings()
    assert daily_limit(visitor, "analyses") == s.demo_max_analyses_per_day
    assert daily_limit(visitor, "uploads") == s.demo_max_uploads_per_day
    assert daily_limit(visitor, "questions") == s.demo_max_questions_per_day
    assert daily_limit(member, "analyses") == s.max_analyses_per_day


async def test_demo_analysis_limit(
    api: AsyncClient, sessions: Sessions, demo: dict[str, uuid.UUID], demo_account: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(get_settings(), "demo_max_analyses_per_day", 1)
    await create_analysis(
        sessions, company_id=demo_account, tender_id=demo["DEMO-DESKTOPS-2026"], model_name="fake"
    )
    r = await api.post(
        "/analyses",
        headers=await demo_token(api),
        json={"tender_id": str(demo["DEMO-WARRANTY-2026"]), "company_id": str(demo_account)},
    )
    assert r.status_code == 429
    assert "shared by every visitor" in r.json()["detail"]


async def test_pinned_examples_cant_be_changed_by_visitors(
    api: AsyncClient, sessions: Sessions, demo: dict[str, uuid.UUID], demo_account: uuid.UUID
) -> None:
    example = await create_analysis(
        sessions, company_id=demo_account, tender_id=demo["DEMO-DESKTOPS-2026"], model_name="fake"
    )
    async with sessions() as s:
        await s.execute(
            update(Analysis)
            .where(Analysis.id == example.id)
            .values(pinned=True, status=AnalysisStatus.AWAITING_DECISION)
        )
        await s.commit()
    h = await demo_token(api)
    decide = await api.post(
        f"/analyses/{example.id}/decision", headers=h, json={"decision": "bid", "decided_by": "x"}
    )
    assert decide.status_code == 403
    ask = await api.post(f"/analyses/{example.id}/questions", headers=h, json={"question": "EMD?"})
    assert ask.status_code == 403
    assert "finished example" in ask.json()["detail"]


async def _upload(
    sessions: Sessions, store: InMemoryObjectStore, company_id: uuid.UUID, at: datetime
) -> tuple[uuid.UUID, str]:
    tender_id, key = uuid.uuid4(), f"uploads/{uuid.uuid4()}.pdf"
    await store.put(key, b"%PDF-1.7 visitor upload")
    async with sessions() as s:
        s.add(
            Tender(
                id=tender_id,
                source=TenderSource.MANUAL,
                source_ref=f"UPLOAD-{tender_id.hex[:8]}",
                title="A visitor's upload",
                owner_company_id=company_id,
                created_at=at,
            )
        )
        await s.flush()
        s.add(
            TenderDocument(
                tender_id=tender_id, filename="t.pdf", file_key=key, sha256=uuid.uuid4().hex,
                uploaded_by_company_id=company_id,
            )
        )  # fmt: skip
        await s.commit()
    return tender_id, key


async def _analysis(
    sessions: Sessions, company_id: uuid.UUID, tender_id: uuid.UUID, at: datetime, pinned: bool
) -> uuid.UUID:
    a = await create_analysis(sessions, company_id=company_id, tender_id=tender_id, model_name="f")
    async with sessions() as s:
        await s.execute(
            update(Analysis)
            .where(Analysis.id == a.id)
            .values(created_at=at, pinned=pinned, thread_id=f"thread-{a.id}")
        )
        await s.commit()
    return a.id


async def test_cleanup_removes_what_visitors_left_a_day_ago(
    sessions: Sessions,
    store: InMemoryObjectStore,
    demo: dict[str, uuid.UUID],
    demo_account: uuid.UUID,
) -> None:
    now = datetime.now(UTC)
    old, recent = now - timedelta(hours=30), now - timedelta(hours=2)
    desktops = demo["DEMO-DESKTOPS-2026"]
    old_visitor = await _analysis(sessions, demo_account, desktops, old, pinned=False)
    recent_visitor = await _analysis(sessions, demo_account, desktops, recent, pinned=False)
    example = await _analysis(sessions, demo_account, desktops, old, pinned=True)
    old_upload, old_key = await _upload(sessions, store, demo_account, old)
    on_old_upload = await _analysis(sessions, demo_account, old_upload, recent, pinned=False)
    kept_upload, kept_key = await _upload(sessions, store, demo_account, old)
    example_on_upload = await _analysis(sessions, demo_account, kept_upload, old, pinned=True)
    fresh_upload, _ = await _upload(sessions, store, demo_account, recent)

    out = await clean_demo(sessions, store, at=now)

    assert out is not None
    async with sessions() as s:
        analyses = set(await s.scalars(select(Analysis.id)))
        tenders = set(await s.scalars(select(Tender.id)))
    assert old_visitor not in analyses and on_old_upload not in analyses
    assert {recent_visitor, example, example_on_upload} <= analyses
    assert old_upload not in tenders
    # Kept: the upload a pinned example is about, a fresh upload, a public tender.
    assert {kept_upload, fresh_upload, desktops} <= tenders
    assert old_key not in store.objects and kept_key in store.objects
    assert set(out.threads) == {f"thread-{old_visitor}", f"thread-{on_old_upload}"}
    assert (out.tenders, out.analyses) == (1, 1)


async def test_cleanup_does_nothing_without_demo_mode(
    sessions: Sessions, store: InMemoryObjectStore
) -> None:
    assert await clean_demo(sessions, store) is None
