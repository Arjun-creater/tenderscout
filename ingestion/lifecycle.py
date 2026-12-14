"""Tender lifecycle: a tender whose bid deadline has passed is CLOSED.

Portals don't tell us when a bid closes; it simply drops off their listing.
Without this, the Tenders page and matching would keep offering tenders
nobody can bid on any more. Run daily by Celery beat and before every fetch.
"""

from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import Tender
from db.models.enums import TenderStatus


async def close_expired_tenders(
    sessions: async_sessionmaker[AsyncSession], now: datetime | None = None
) -> int:
    """Mark OPEN tenders past their deadline as CLOSED. Returns how many.

    Only OPEN ones: CANCELLED and AWARDED say more than CLOSED and are kept.
    A tender with no deadline stays open (we can't know).
    """
    now = now or datetime.now(UTC)
    async with sessions() as session, session.begin():
        result = await session.execute(
            update(Tender)
            .where(Tender.status == TenderStatus.OPEN, Tender.bid_deadline < now)
            .values(status=TenderStatus.CLOSED)
        )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
