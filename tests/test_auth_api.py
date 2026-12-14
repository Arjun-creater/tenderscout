"""Accounts end to end through the API: signup, login, logout, sessions,
lockout, password reset, and one company never seeing another's data.

No test login shortcut here (unlike the other API tests): every request
carries a real session token."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.runner import create_analysis
from apps.api import accounts
from apps.api.auth import SESSION_COOKIE
from apps.api.main import create_app
from apps.api.routes import auth as auth_routes
from core.config import get_settings
from db.models import PasswordReset, Tender, User, UserSession
from db.session import get_sessions
from notifications.channels import SmtpConfig

pytestmark = pytest.mark.db

PASSWORD = "tender-2026"


@pytest.fixture
async def api(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_sessions] = lambda: sessions
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Captures account emails instead of sending them."""
    sent: list[dict[str, Any]] = []

    async def send(_cfg: SmtpConfig, **kw: Any) -> None:
        sent.append(kw)

    cfg = SmtpConfig("smtp.test", 25, None, None, False, "TS <ts@test>")
    monkeypatch.setattr(auth_routes, "smtp_config", lambda _s: cfg)
    monkeypatch.setattr(auth_routes, "send_email", send)
    return sent


def signup_body(email: str, **over: Any) -> dict[str, Any]:
    return {
        "full_name": "Asha Verma",
        "mobile": "9876543210",
        "email": email,
        "company_name": f"Company of {email}",
        "password": PASSWORD,
        "wants_telegram_digest": True,
        **over,
    }


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def signup(api: AsyncClient, email: str | None = None) -> tuple[str, dict[str, Any]]:
    email = email or f"{uuid.uuid4().hex[:8]}@firm.example"
    r = await api.post("/auth/signup", json=signup_body(email))
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    me = (await api.get("/auth/me", headers=bearer(token))).json()
    return token, me


async def login(api: AsyncClient, email: str, password: str = PASSWORD, **kw: Any) -> Any:
    return await api.post("/auth/login", json={"email": email, "password": password, **kw})


# --- signup / login / logout -----------------------------------------------------------


async def test_signup_creates_a_user_and_company_and_logs_in(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    token, me = await signup(api, "Owner@Firm.example")
    assert me["email"] == "owner@firm.example"  # one account per address, any case
    assert me["company_name"] == "Company of Owner@Firm.example"

    async with sessions() as s:
        user = await s.scalar(select(User).where(User.email == "owner@firm.example"))
        assert user is not None
        assert user.mobile == "+919876543210" and user.wants_telegram_digest
        assert user.password_hash.startswith("$argon2id$")  # never the password itself
        stored = await s.scalar(
            select(UserSession.token_hash).where(UserSession.user_id == user.id)
        )
        assert stored == accounts.hash_token(token) and stored != token

    again = await api.post("/auth/signup", json=signup_body("owner@firm.example"))
    assert again.status_code == 400 and "already exists" in again.json()["detail"]


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"password": "short1"}, 400),
        ({"password": "no-digits-here"}, 400),
        ({"mobile": "12345"}, 422),
        ({"email": "not-an-email"}, 422),
        ({"company_name": "  "}, 422),
    ],
)
async def test_signup_validation(api: AsyncClient, over: dict[str, str], code: int) -> None:
    r = await api.post("/auth/signup", json={**signup_body("v@firm.example"), **over})
    assert r.status_code == code


async def test_wrong_email_and_wrong_password_look_the_same(api: AsyncClient) -> None:
    await signup(api, "known@firm.example")
    wrong_password = await login(api, "known@firm.example", "wrong-pass-1")
    unknown_email = await login(api, "nobody@firm.example")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json() == {"detail": accounts.BAD_LOGIN}


async def test_keep_me_logged_in_sets_a_longer_session(api: AsyncClient) -> None:
    await signup(api, "stay@firm.example")
    short = (await login(api, "stay@firm.example")).json()
    long = (await login(api, "stay@firm.example", remember=True)).json()
    gap = datetime.fromisoformat(long["expires_at"]) - datetime.fromisoformat(short["expires_at"])
    assert gap > timedelta(days=29)


async def test_the_cookie_works_like_the_bearer_header(api: AsyncClient) -> None:
    token, me = await signup(api)
    r = await api.get("/auth/me", cookies={SESSION_COOKIE: token})
    assert r.status_code == 200 and r.json()["company_id"] == me["company_id"]


async def test_logout_ends_the_session(api: AsyncClient) -> None:
    token, _ = await signup(api)
    assert (await api.post("/auth/logout", headers=bearer(token))).status_code == 204
    assert (await api.get("/auth/me", headers=bearer(token))).status_code == 401
    # Logging out again, or with no session at all, is not an error.
    assert (await api.post("/auth/logout", headers=bearer(token))).status_code == 204


async def test_an_expired_session_is_refused(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    token, _ = await signup(api)
    async with sessions() as s, s.begin():
        await s.execute(
            update(UserSession)
            .where(UserSession.token_hash == accounts.hash_token(token))
            .values(expires_at=accounts.now() - timedelta(seconds=1))
        )
    assert (await api.get("/auth/me", headers=bearer(token))).status_code == 401


async def test_repeated_wrong_passwords_lock_the_account(api: AsyncClient) -> None:
    await signup(api, "target@firm.example")
    for _ in range(accounts.MAX_FAILED):
        await login(api, "target@firm.example", "guess-0000")
    locked = await login(api, "target@firm.example")  # even the right password
    assert locked.status_code == 401 and "Too many" in locked.json()["detail"]


# --- access ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/companies", "/tenders", "/matching/runs", "/auth/me"])
async def test_no_session_no_data(api: AsyncClient, path: str) -> None:
    r = await api.get(path)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


async def test_one_company_never_sees_anothers_data(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession], demo: dict[str, uuid.UUID]
) -> None:
    mine, me = await signup(api)
    _, other = await signup(api)
    theirs = other["company_id"]
    async with sessions() as s:
        tender_id = await s.scalar(select(Tender.id).limit(1))
    assert tender_id is not None
    their_analysis = await create_analysis(
        sessions, company_id=uuid.UUID(theirs), tender_id=tender_id, model_name="fake"
    )
    h = bearer(mine)

    assert (await api.get(f"/companies/{me['company_id']}", headers=h)).status_code == 200
    for path in [
        f"/companies/{theirs}",
        f"/companies/{theirs}/documents",
        f"/companies/{theirs}/matches",
        f"/analyses/{their_analysis.id}",
        f"/analyses/{their_analysis.id}/events",
        f"/matching/runs?company_id={theirs}",
    ]:
        r = await api.get(path, headers=h)
        # 404, as for an id that doesn't exist: ids can't be probed.
        assert r.status_code == 404, path

    start = await api.post(
        "/analyses", headers=h, json={"tender_id": str(tender_id), "company_id": theirs}
    )
    assert start.status_code == 404
    listed = (await api.get("/companies", headers=h)).json()
    assert [c["id"] for c in listed] == [me["company_id"]]


# --- password reset ----------------------------------------------------------------------


async def test_password_reset_by_email(api: AsyncClient, outbox: list[dict[str, Any]]) -> None:
    old_token, _ = await signup(api, "forgot@firm.example")

    # Unknown address: the same answer, and no email.
    assert (
        await api.post("/auth/password-reset", json={"email": "x@firm.example"})
    ).status_code == 202
    assert outbox == []

    r = await api.post("/auth/password-reset", json={"email": "Forgot@firm.example"})
    assert r.status_code == 202
    (mail,) = outbox
    assert mail["to"] == "forgot@firm.example"
    link = next(w for w in mail["text"].split() if "/reset-password?token=" in w)
    reset_token = link.split("token=")[1]

    weak = await api.post(
        "/auth/password-reset/confirm", json={"token": reset_token, "password": "weak"}
    )
    assert weak.status_code == 400
    ok = await api.post(
        "/auth/password-reset/confirm", json={"token": reset_token, "password": "new-pass-99"}
    )
    assert ok.status_code == 204

    # Every old session is logged out; the new password works; the link is spent.
    assert (await api.get("/auth/me", headers=bearer(old_token))).status_code == 401
    assert (await login(api, "forgot@firm.example", "new-pass-99")).status_code == 200
    assert (await login(api, "forgot@firm.example")).status_code == 401
    reuse = await api.post(
        "/auth/password-reset/confirm", json={"token": reset_token, "password": "another-1"}
    )
    assert reuse.status_code == 400 and "expired or was already used" in reuse.json()["detail"]


async def test_without_email_reset_says_it_is_unavailable(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A site running without SMTP says so, the same way for every address,
    and creates no reset link that could never be delivered."""
    monkeypatch.setattr(auth_routes, "smtp_config", lambda _s: None)
    await signup(api, "nomail@firm.example")
    for email in ("nomail@firm.example", "nobody@firm.example"):
        r = await api.post("/auth/password-reset", json={"email": email})
        assert r.status_code == 503
        assert r.json()["detail"] == auth_routes.RESET_UNAVAILABLE
    async with sessions() as s:
        resets = await s.scalar(
            select(func.count())
            .select_from(PasswordReset)
            .join(User, User.id == PasswordReset.user_id)
            .where(User.email == "nomail@firm.example")
        )
    assert resets == 0


# --- abuse limits ------------------------------------------------------------------------


async def test_reset_emails_per_account_are_capped(
    api: AsyncClient, outbox: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_reset_emails_per_hour", 2)
    await signup(api, "flooded@firm.example")
    for _ in range(4):
        r = await api.post("/auth/password-reset", json={"email": "flooded@firm.example"})
        assert r.status_code == 202  # the same answer every time: nothing to learn
    assert len(outbox) == 2


async def test_signups_per_hour_are_capped(
    api: AsyncClient, sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with sessions() as s:
        already = await accounts.signups_in_last_hour(s)
    monkeypatch.setattr(get_settings(), "max_signups_per_hour", already + 1)
    await signup(api)
    r = await api.post("/auth/signup", json=signup_body("second@firm.example"))
    assert r.status_code == 429
