"""Listing embeddings: one vector per tender, from its listing fields.

Matching compares a company with every open tender. Chunk embeddings exist
only once a PDF is parsed, and most fetched listings (GeM rows) have no PDF
yet, so each tender also gets a vector of its listing: title, buyer,
category and location. It's one short text per tender, embedded in batches.

Filled lazily (`ensure_listing_embeddings`) right before each daily match,
not in every place a tender is created: one function, one call site per
run, and no tender is ever missed because a new creation path forgot it.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import Embedder
from db.models import Tender

log = logging.getLogger(__name__)

BATCH = 64


def listing_text(t: Tender) -> str:
    parts = [t.title, t.category, t.organization, t.location]
    return " | ".join(p for p in parts if p)


async def ensure_listing_embeddings(
    sessions: async_sessionmaker[AsyncSession], embedder: Embedder, *, limit: int = 5000
) -> int:
    """Embed tenders that have no listing embedding yet. Returns how many."""
    done = 0
    while done < limit:
        async with sessions() as session, session.begin():
            tenders = list(
                await session.scalars(
                    select(Tender)
                    .where(Tender.listing_embedding.is_(None))
                    .order_by(Tender.created_at)
                    .limit(BATCH)
                    .with_for_update(skip_locked=True)  # two workers never embed the same rows
                )
            )
            if not tenders:
                break
            vectors = await embedder.embed([listing_text(t) for t in tenders])
            for t, v in zip(tenders, vectors, strict=True):
                t.listing_embedding = v
            done += len(tenders)
    if done:
        log.info("embedded %d tender listings", done)
    return done
