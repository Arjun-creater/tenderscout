"""Send each company its digest of new, good matches, once.

Why a separate daily task and not a node at the end of the matching graph:
sending can fail (Telegram down, SMTP misconfigured) and retrying it must
never re-run paid LLM calls. Matches are stored first; this task only reads
them, sends, and marks them `notified_at`. A match is marked as sent only
if at least one channel delivered it, so an outage means "tomorrow", not
"never".

Per company, the pending matches are locked (SELECT ... FOR UPDATE SKIP
LOCKED) for the duration of the send, so two overlapping digest runs can't
both send the same match.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import Settings
from db.models import AuditLog, Company, Match, Tender
from db.models.enums import TenderStatus
from notifications.channels import (
    Channel,
    EmailChannel,
    NotifyError,
    Recipient,
    SmtpConfig,
    TelegramChannel,
)
from notifications.digest_format import DigestItem, build_digest

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DigestResult:
    company_id: uuid.UUID
    items: int
    delivered: list[str]  # channel names that succeeded
    failed: list[str]
    status: str  # sent | failed | no_channel


def smtp_config(s: Settings) -> SmtpConfig | None:
    """SMTP settings, or None when SMTP_HOST is unset (email is then skipped)."""
    if not s.smtp_host:
        return None
    return SmtpConfig(
        host=s.smtp_host,
        port=s.smtp_port,
        username=s.smtp_username,
        password=s.smtp_password.get_secret_value() if s.smtp_password else None,
        starttls=s.smtp_starttls,
        sender=s.smtp_from,
    )


def build_channels(s: Settings) -> list[Channel]:
    channels: list[Channel] = []
    if s.telegram_bot_token:
        channels.append(TelegramChannel(s.telegram_bot_token.get_secret_value()))
    if cfg := smtp_config(s):
        channels.append(EmailChannel(cfg))
    return channels


def _pending(
    company_id: uuid.UUID, min_score: int, now: datetime, limit: int
) -> Select[Match, Tender]:
    return (
        select(Match, Tender)
        .join(Tender, Tender.id == Match.tender_id)
        .where(
            Match.company_id == company_id,
            Match.notified_at.is_(None),
            Match.llm_score >= min_score,
            Tender.status == TenderStatus.OPEN,
            or_(Tender.bid_deadline.is_(None), Tender.bid_deadline > now),
        )
        .order_by(Match.llm_score.desc(), Tender.bid_deadline.asc().nulls_last())
        .limit(limit)
        .with_for_update(of=Match, skip_locked=True)
    )


async def send_digests(
    sessions: async_sessionmaker[AsyncSession],
    channels: list[Channel],
    *,
    min_score: int = 60,
    max_items: int = 10,
    app_url: str = "http://localhost:3000",
    now: datetime | None = None,
) -> list[DigestResult]:
    now = now or datetime.now(UTC)
    run_id = f"digest-{now:%Y-%m-%d}"
    async with sessions() as session:
        company_ids = list(
            await session.scalars(
                select(Match.company_id)
                .where(Match.notified_at.is_(None), Match.llm_score >= min_score)
                .distinct()
            )
        )
    results = []
    for cid in company_ids:
        result = await _send_one(
            sessions, channels, cid, min_score, max_items, app_url, now, run_id
        )
        if result is not None:  # None: only stale matches (closed / past deadline)
            results.append(result)
    return results


async def _send_one(
    sessions: async_sessionmaker[AsyncSession],
    channels: list[Channel],
    company_id: uuid.UUID,
    min_score: int,
    max_items: int,
    app_url: str,
    now: datetime,
    run_id: str,
) -> DigestResult | None:
    async with sessions() as session, session.begin():
        company = await session.get(Company, company_id)
        assert company is not None
        rows = (await session.execute(_pending(company_id, min_score, now, max_items))).all()
        if not rows:
            return None
        to = Recipient(company.name, company.telegram_chat_id, company.notify_email)
        usable = [c for c in channels if c.accepts(to)]
        if not usable:
            log.info("company %s has new matches but no digest channel set up", company_id)
            return DigestResult(company_id, len(rows), [], [], "no_channel")

        digest = build_digest(
            company.name,
            [
                DigestItem(
                    tender_id=t.id,
                    title=t.title,
                    organization=t.organization,
                    value=t.value_estimate,
                    bid_deadline=t.bid_deadline,
                    score=round(m.llm_score or 0),
                    reason=m.llm_reason,
                    concerns=list(m.concerns or []),
                )
                for m, t in rows
            ],
            app_url=app_url,
            now=now,
        )
        delivered, failed = [], []
        for channel in usable:
            started = time.perf_counter()
            error = None
            try:
                await channel.send(to, digest)
                delivered.append(channel.name)
            except NotifyError as exc:
                error = str(exc)
                failed.append(channel.name)
                log.warning("digest via %s failed for %s: %s", channel.name, company_id, exc)
            # Notifications are tool calls too: who was sent what, and whether it worked.
            session.add(
                AuditLog(
                    run_id=run_id,
                    node="digest",
                    tool=f"notify.{channel.name}",
                    input={"company_id": str(company_id), "matches": len(rows)},
                    output_summary="delivered" if error is None else None,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error=error,
                )
            )
        if delivered:
            for m, _ in rows:
                m.notified_at = now
    return DigestResult(company_id, len(rows), delivered, failed, "sent" if delivered else "failed")
