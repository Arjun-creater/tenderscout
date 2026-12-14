"""Tenders past their deadline close; a re-listed one with a new deadline reopens."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import Tender
from db.models.enums import TenderSource, TenderStatus
from ingestion.fetchers.base import TenderListing
from ingestion.fetchers.runner import upsert_tender
from ingestion.lifecycle import close_expired_tenders

pytestmark = pytest.mark.db

Sessions = async_sessionmaker[AsyncSession]
NOW = datetime.now(UTC)


async def _add(
    sessions: Sessions, ref: str, deadline: datetime | None, status: TenderStatus
) -> None:
    async with sessions() as s, s.begin():
        s.add(
            Tender(
                source=TenderSource.GEM,
                source_ref=ref,
                title=ref,
                bid_deadline=deadline,
                status=status,
            )
        )


async def _statuses(sessions: Sessions) -> dict[str, TenderStatus]:
    async with sessions() as s:
        return {t.source_ref: t.status for t in await s.scalars(select(Tender))}


async def test_only_open_tenders_past_their_deadline_close(sessions: Sessions) -> None:
    await _add(sessions, "past", NOW - timedelta(hours=1), TenderStatus.OPEN)
    await _add(sessions, "future", NOW + timedelta(days=3), TenderStatus.OPEN)
    await _add(sessions, "no-deadline", None, TenderStatus.OPEN)
    await _add(sessions, "awarded", NOW - timedelta(days=9), TenderStatus.AWARDED)

    assert await close_expired_tenders(sessions) == 1
    assert await _statuses(sessions) == {
        "past": TenderStatus.CLOSED,
        "future": TenderStatus.OPEN,
        "no-deadline": TenderStatus.OPEN,
        "awarded": TenderStatus.AWARDED,
    }
    assert await close_expired_tenders(sessions) == 0  # idempotent


def _listing(ref: str, deadline: datetime) -> TenderListing:
    return TenderListing(
        source=TenderSource.GEM, source_ref=ref, title=ref, bid_deadline=deadline, document_urls=[]
    )


async def test_an_extended_deadline_reopens_a_closed_tender(sessions: Sessions) -> None:
    await _add(sessions, "extended", NOW - timedelta(days=1), TenderStatus.CLOSED)
    await _add(sessions, "cancelled", NOW - timedelta(days=1), TenderStatus.CANCELLED)
    async with sessions() as s, s.begin():
        await upsert_tender(s, _listing("extended", NOW + timedelta(days=7)))
        await upsert_tender(s, _listing("cancelled", NOW + timedelta(days=7)))
    assert await _statuses(sessions) == {
        "extended": TenderStatus.OPEN,
        "cancelled": TenderStatus.CANCELLED,
    }
