"""Log the test client in, for API tests that are about something else.

The real login is tested in tests/test_auth_api.py. Elsewhere, requests act
as a user of the first company in the database (the demo company), which is
what the web app showed before accounts existed.
"""

import uuid

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.api.auth import Principal, current_user
from db.models import Company


def log_in_as_demo(app: FastAPI, sessions: async_sessionmaker[AsyncSession] | None) -> None:
    """The company is looked up at the first request and then kept, like a
    real session: a company a test adds later can't take its place."""
    me: list[Principal] = []

    async def demo_user() -> Principal:
        if not me:
            company_id = None
            if sessions is not None:
                async with sessions() as s:
                    company_id = await s.scalar(select(Company.id).order_by(Company.created_at))
            if company_id is None:  # no company yet: don't keep a made-up one
                return Principal(user_id=uuid.uuid4(), company_id=uuid.uuid4())
            me.append(Principal(user_id=uuid.uuid4(), company_id=company_id))
        return me[0]

    app.dependency_overrides[current_user] = demo_user
