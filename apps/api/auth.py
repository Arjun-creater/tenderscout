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
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import ColumnElement, or_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.accounts import user_for_token
from db.models import Tender
from db.session import get_sessions

SESSION_COOKIE = "ts_session"


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    company_id: uuid.UUID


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
            return Principal(user_id=user.id, company_id=user.company_id)
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Log in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )


CurrentUser = Annotated[Principal, Depends(current_user)]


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
