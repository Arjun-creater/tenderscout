"""Who is asking: FastAPI dependencies for the logged-in user.

The token arrives one of two ways, and both are the same session token:
- `Authorization: Bearer <token>`: the web app's server components forward
  it from the cookie they can read;
- the `ts_session` cookie itself: browser calls go through the web app's
  /api rewrite (same origin), so the browser attaches the cookie.

The cookie is httpOnly (page scripts can't read it, so XSS can't steal it)
and SameSite=Lax (other sites' forms and scripts can't send it with a POST,
which is the CSRF protection for the cookie path).

Ownership: a company or analysis that isn't yours is a 404, exactly like one
that doesn't exist, so ids can't be probed.

Demo mode: the shared demo account (settings.demo_email) is marked on the
Principal, and the routes that would let one visitor spoil the demo for the
next refuse it (`refuse_in_demo`) or give it tighter limits (`daily_limit`).
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import ColumnElement, or_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.accounts import is_demo_email, user_for_token
from core.config import get_settings
from db.models import Tender
from db.session import get_sessions

SESSION_COOKIE = "ts_session"


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    company_id: uuid.UUID
    is_demo: bool = False  # the shared demo account


def session_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return request.cookies.get(SESSION_COOKIE)


async def current_user(
    request: Request,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessions)],
) -> Principal:
    token = session_token(request)
    if token:
        async with sessions() as s:
            user = await user_for_token(s, token)
        if user is not None:
            return Principal(
                user_id=user.id, company_id=user.company_id, is_demo=is_demo_email(user.email)
            )
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Log in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )


CurrentUser = Annotated[Principal, Depends(current_user)]


DEMO_READ_ONLY = (
    "This is the shared demo account, so its company profile can't be changed. "
    "Sign up free to set up your own company."
)


def refuse_in_demo(user: Principal, detail: str = DEMO_READ_ONLY) -> None:
    """403 for the demo account: things one visitor could change for everyone."""
    if user.is_demo:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail)


def daily_limit(user: Principal, kind: str) -> int:
    """Per-company limit per rolling 24 hours: "analyses", "questions" or
    "uploads". Tighter for the demo account, whose quota every visitor shares."""
    s = get_settings()
    if user.is_demo:
        return {
            "analyses": s.demo_max_analyses_per_day,
            "questions": s.demo_max_questions_per_day,
            "uploads": s.demo_max_uploads_per_day,
        }[kind]
    return {
        "analyses": s.max_analyses_per_day,
        "questions": s.max_questions_per_day,
        "uploads": s.max_uploads_per_day,
    }[kind]


def not_found(company_id: uuid.UUID) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"No company {company_id}.")


def check_company(user: Principal, company_id: uuid.UUID) -> None:
    if company_id != user.company_id:
        raise not_found(company_id)


async def owned_company(company_id: uuid.UUID, user: CurrentUser) -> uuid.UUID:
    """The `{company_id}` path parameter, once it is known to be the user's."""
    check_company(user, company_id)
    return company_id


# Use as the type of a route's `company_id` parameter.
OwnCompany = Annotated[uuid.UUID, Depends(owned_company)]


# --- tenders ---------------------------------------------------------------------------
# Fetched tenders are public notices: everyone sees them. An uploaded PDF is
# private to the company that uploaded it (Tender.owner_company_id), because
# people upload what they were sent, and it may not be public at all.


def visible_tenders(company_id: uuid.UUID) -> ColumnElement[bool]:
    """WHERE clause: public tenders, plus this company's own uploads."""
    return or_(Tender.owner_company_id.is_(None), Tender.owner_company_id == company_id)


def can_see(user: Principal, tender: Tender | None) -> bool:
    return tender is not None and tender.owner_company_id in (None, user.company_id)


async def visible_tender(session: AsyncSession, tender_id: uuid.UUID, user: Principal) -> Tender:
    """The tender, or 404: someone else's upload looks exactly like a missing one."""
    tender = await session.get(Tender, tender_id)
    if tender is None or not can_see(user, tender):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tender not found")
    return tender
