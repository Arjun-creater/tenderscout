"""Accounts over HTTP. The web app's server actions are the only caller.

POST /auth/signup                  new user + company, logged in
POST /auth/login                   a session token
POST /auth/demo                    a session for the shared demo account (no password)
POST /auth/logout                  end this session
GET  /auth/me                      who the token belongs to
POST /auth/password-reset          email a one-time link (always 202)
POST /auth/password-reset/confirm  set a new password with that link

The token is returned in the body; the web app puts it in an httpOnly cookie
on its own origin (apps/web/src/lib/session.ts). Rules live in
apps/api/accounts.py.
"""

import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api import accounts
from apps.api.auth import CurrentUser, session_token
from core.config import get_settings
from db.models import Company, User
from db.session import get_sessions
from notifications.channels import NotifyError, send_email
from notifications.digest import smtp_config

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])
Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class Signup(BaseModel):
    full_name: Name
    mobile: Annotated[str, StringConstraints(pattern=accounts.MOBILE_RE.pattern)] | None = Field(
        default=None, description="10 digits, without +91."
    )
    email: EmailStr
    company_name: Name
    password: str = Field(max_length=128)
    wants_telegram_digest: bool = False


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)
    remember: bool = False


class SessionOut(BaseModel):
    token: str
    expires_at: datetime
    remember: bool


class Me(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    company_id: uuid.UUID
    company_name: str
    is_demo: bool = Field(
        default=False, description="The shared demo account: read-only profile, tighter limits."
    )


class ResetRequest(BaseModel):
    email: EmailStr


class ResetConfirm(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(max_length=128)


def _bad(exc: accounts.AuthError, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(code, str(exc))


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: Signup, sessions: Sessions) -> SessionOut:
    async with sessions() as s:
        # A site-wide brake on scripted sign-ups: each company gets daily
        # matching (LLM calls), so mass-created accounts cost real quota.
        if await accounts.signups_in_last_hour(s) >= get_settings().max_signups_per_hour:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many new accounts right now. Please try again in an hour.",
            )
        try:
            _, new = await accounts.signup(
                s,
                email=body.email,
                password=body.password,
                full_name=body.full_name,
                company_name=body.company_name,
                mobile=body.mobile,
                wants_telegram_digest=body.wants_telegram_digest,
            )
        except accounts.AuthError as exc:
            raise _bad(exc) from None
        await s.commit()
    return SessionOut(token=new.token, expires_at=new.expires_at, remember=False)


@router.post("/login")
async def login(body: Login, sessions: Sessions) -> SessionOut:
    async with sessions() as s:
        try:
            new = await accounts.login(
                s, email=body.email, password=body.password, remember=body.remember
            )
        except accounts.AuthError as exc:
            await s.commit()  # keep the failed-attempt count
            raise _bad(exc, status.HTTP_401_UNAUTHORIZED) from None
        await s.commit()
    return SessionOut(token=new.token, expires_at=new.expires_at, remember=body.remember)


@router.post("/demo")
async def demo(sessions: Sessions) -> SessionOut:
    """Log in as the shared demo account, for recruiters and anyone looking
    around. No password: the account is limited instead (apps/api/auth.py)."""
    async with sessions() as s:
        new = await accounts.demo_login(s)
        if new is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "The demo isn't available right now.")
        await s.commit()
    return SessionOut(token=new.token, expires_at=new.expires_at, remember=False)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, sessions: Sessions) -> None:
    # No login required: logging out with a dead token is still a success.
    if token := session_token(request):
        async with sessions() as s:
            await accounts.logout(s, token)
            await s.commit()


@router.get("/me")
async def me(user: CurrentUser, sessions: Sessions) -> Me:
    async with sessions() as s:
        u = await s.get(User, user.user_id)
        c = await s.get(Company, user.company_id)
    assert u is not None and c is not None  # the session was just found for them
    return Me(
        user_id=u.id,
        email=u.email,
        full_name=u.full_name,
        company_id=c.id,
        company_name=c.name,
        is_demo=user.is_demo,
    )


RESET_UNAVAILABLE = (
    "Password reset by email isn't available on TenderScout yet. "
    "If you're locked out, contact the TenderScout team."
)


async def _send_reset(to: str, name: str, token: str) -> None:
    s = get_settings()
    cfg = smtp_config(s)
    if cfg is None:
        log.warning("SMTP_HOST is unset: password-reset email not sent")
        return
    link = f"{s.app_base_url.rstrip('/')}/reset-password?token={token}"
    text = (
        f"Hello {name},\n\n"
        "Someone asked to reset the password for your TenderScout account.\n"
        f"Set a new one here (the link works once, for {accounts.RESET_VALID.seconds // 60} "
        f"minutes):\n\n{link}\n\n"
        "If it wasn't you, ignore this email: your password stays the same.\n"
    )
    try:
        await send_email(cfg, to=to, subject="Reset your TenderScout password", text=text)
    except NotifyError as exc:
        log.error("password-reset email failed: %s", exc)  # never the link: it's a credential


@router.post("/password-reset", status_code=status.HTTP_202_ACCEPTED)
async def request_reset(body: ResetRequest, sessions: Sessions, tasks: BackgroundTasks) -> None:
    """Always 202, account or not; the email goes out after the response, so
    the response time doesn't reveal whether the account exists either."""
    if smtp_config(get_settings()) is None:
        # A site running without email can't send the link. Say so, the same
        # way for every address, instead of a "check your inbox" that never comes.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, RESET_UNAVAILABLE)
    async with sessions() as s:
        found = await accounts.start_reset(
            s, body.email, max_per_hour=get_settings().max_reset_emails_per_hour
        )
        await s.commit()
    if found:
        user, token = found
        tasks.add_task(_send_reset, user.email, user.full_name, token)


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_reset(body: ResetConfirm, sessions: Sessions) -> None:
    async with sessions() as s:
        try:
            await accounts.finish_reset(s, body.token, body.password)
        except accounts.AuthError as exc:
            raise _bad(exc) from None
        await s.commit()
