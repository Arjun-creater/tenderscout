"""The daily digest: who gets what, exactly once, safely formatted."""

import json
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import AuditLog, Company, Match, Tender
from db.models.enums import TenderStatus
from notifications import channels
from notifications.channels import (
    EmailChannel,
    FakeChannel,
    NotifyError,
    Recipient,
    SmtpConfig,
    TelegramChannel,
)
from notifications.digest import send_digests
from notifications.digest_format import TELEGRAM_LIMIT, DigestItem, build_digest
from scripts.demo_listings import seed_listings

NOW = datetime(2026, 12, 12, 2, 30, tzinfo=UTC)


def item(title: str = "Supply of laptops", score: int = 80, **kw: object) -> DigestItem:
    fields: dict[str, object] = {
        "tender_id": uuid.uuid4(),
        "title": title,
        "organization": "AIIMS New Delhi",
        "value": Decimal("1800000"),
        "bid_deadline": NOW + timedelta(days=12, hours=1),
        "score": score,
        "reason": "Core line of work.",
        "concerns": [],
    }
    fields.update(kw)
    return DigestItem(**fields)  # type: ignore[arg-type]


# --- formatting (pure) ---------------------------------------------------------------


def test_digest_contents() -> None:
    d = build_digest(
        "Sharma Electricals",
        [item(), item("CCTV for depots", 65, concerns=["Needs ISO 27001"], value=None)],
        app_url="https://app.example/",
        now=NOW,
    )
    assert d.subject == "2 new tenders for Sharma Electricals"
    assert "1. [80] Supply of laptops" in d.text
    assert "AIIMS New Delhi · ₹18.0 lakh · 12 days left" in d.text
    assert "value not published" in d.text and "Check: Needs ISO 27001" in d.text
    assert "https://app.example/tenders/" in d.text  # no double slash
    assert "<b>80</b>" in d.telegram_html and "⚠ Check: Needs ISO 27001" in d.telegram_html
    assert build_digest("X", [item()], app_url="u", now=NOW).subject == "1 new tender for X"


def test_portal_text_is_escaped() -> None:
    d = build_digest(
        "A & B <Traders>",
        [item('Laptops <script>alert(1)</script> & "UPS"', organization="R&D <cell>")],
        app_url="https://app.example",
        now=NOW,
    )
    for html in (d.html, d.telegram_html):
        assert "<script>" not in html and "&lt;script&gt;" in html
        assert "R&amp;D &lt;cell&gt;" in html
    assert "A &amp; B &lt;Traders&gt;" in d.telegram_html


def test_telegram_message_fits_the_limit() -> None:
    items = [item("Laptops " + "x" * 600, reason="r" * 300) for _ in range(15)]
    d = build_digest("Co", items, app_url="https://app.example", now=NOW)
    assert len(d.telegram_html) <= TELEGRAM_LIMIT
    assert "more by email / in the app" in d.telegram_html
    assert d.telegram_html.count("<b>") == d.telegram_html.count("</b>")  # no cut tags
    assert len(d.text.splitlines()) > 15 * 3  # email keeps everything


# --- channels ------------------------------------------------------------------------


async def test_telegram_request_and_errors_hide_the_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if json.loads(request.content)["chat_id"] == "bad":
            return httpx.Response(
                400, json={"ok": False, "description": "Bad Request: chat not found"}
            )
        return httpx.Response(200, json={"ok": True, "result": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tg = TelegramChannel("123:SECRET", client=client)
        digest = build_digest("Co", [item()], app_url="https://app.example", now=NOW)
        await tg.send(Recipient("Co", "42", None), digest)
        body = json.loads(seen[0].content)
        assert seen[0].url.path == "/bot123:SECRET/sendMessage"
        assert body["chat_id"] == "42" and body["parse_mode"] == "HTML"
        assert body["link_preview_options"] == {"is_disabled": True}

        with pytest.raises(NotifyError) as err:
            await tg.send(Recipient("Co", "bad", None), digest)
    assert "chat not found" in str(err.value) and "SECRET" not in str(err.value)
    assert not tg.accepts(Recipient("Co", None, "a@b.example"))


async def test_email_message_and_smtp_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = EmailChannel(SmtpConfig("smtp.example", 587, None, None, True, "TS <ts@x.example>"))
    to = Recipient("Co", None, "owner@co.example")
    digest = build_digest("Co", [item()], app_url="https://app.example", now=NOW)
    sent: list[EmailMessage] = []
    monkeypatch.setattr(channels, "_send_sync", lambda _cfg, msg: sent.append(msg))
    await ch.send(to, digest)
    (msg,) = sent
    assert msg["To"] == "owner@co.example" and msg["Subject"] == digest.subject
    assert [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]

    def refuse(_cfg: object, _msg: object) -> None:
        raise smtplib.SMTPRecipientsRefused({"owner@co.example": (550, b"no")})

    monkeypatch.setattr(channels, "_send_sync", refuse)
    with pytest.raises(NotifyError, match="SMTP error"):
        await ch.send(to, digest)


# --- send_digests (DB) ---------------------------------------------------------------


@pytest.fixture
async def scored(
    demo: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> dict[str, uuid.UUID]:
    """Matches for the demo company: three good, one weak, one on a closed tender."""
    ids = await seed_listings(sessions)
    plan = {"DEMO-L-01": 90, "DEMO-L-02": 75, "DEMO-L-03": 62, "DEMO-L-14": 20, "DEMO-L-31": 95}
    async with sessions() as s, s.begin():
        for ref, score in plan.items():
            s.add(
                Match(
                    company_id=demo["company"],
                    tender_id=ids[ref],
                    embedding_score=0.5,
                    llm_score=score,
                    llm_reason=f"reason {ref}",
                    concerns=[],
                )
            )
    return {**demo, **ids}


async def _notified(sessions: async_sessionmaker[AsyncSession]) -> set[uuid.UUID]:
    async with sessions() as s:
        return set(await s.scalars(select(Match.tender_id).where(Match.notified_at.is_not(None))))


@pytest.mark.db
async def test_sends_good_open_matches_once(
    scored: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    ch = FakeChannel()
    (result,) = await send_digests(sessions, [ch], now=datetime.now(UTC))
    assert (result.items, result.status, result.delivered) == (3, "sent", ["fake"])

    (to, digest), = ch.sent  # fmt: skip
    assert to.company_name == "Sharma Electricals Pvt Ltd"
    assert to.email == "owner@sharma-electricals.example"
    lines = [ln for ln in digest.text.splitlines() if ln[:2] in {"1.", "2.", "3."}]
    assert [ln.split("]")[0] for ln in lines] == ["1. [90", "2. [75", "3. [62"]  # best first
    assert "Construction of boundary wall" not in digest.text  # score 20
    assert "record room" not in digest.text  # closed tender

    assert await _notified(sessions) == {scored[r] for r in ("DEMO-L-01", "DEMO-L-02", "DEMO-L-03")}
    assert await send_digests(sessions, [ch]) == []  # nothing new: nothing sent
    assert len(ch.sent) == 1

    async with sessions() as s:
        audit = await s.scalar(select(AuditLog).where(AuditLog.tool == "notify.fake"))
    assert audit is not None and audit.input["matches"] == 3 and audit.error is None


@pytest.mark.db
async def test_failed_send_is_retried_next_time(
    scored: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    (r,) = await send_digests(sessions, [FakeChannel(fail=True)])
    assert (r.status, r.failed) == ("failed", ["fake"])
    assert await _notified(sessions) == set()
    async with sessions() as s:
        audit = await s.scalar(select(AuditLog).where(AuditLog.tool == "notify.fake"))
    assert audit is not None and audit.error == "fake outage"

    # One channel down, one up: delivered, so marked.
    (r,) = await send_digests(sessions, [FakeChannel(name="down", fail=True), FakeChannel()])
    assert (r.status, r.delivered, r.failed) == ("sent", ["fake"], ["down"])
    assert len(await _notified(sessions)) == 3


@pytest.mark.db
async def test_company_without_channels_keeps_its_matches(
    scored: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as s, s.begin():
        await s.execute(update(Company).values(notify_email=None, telegram_chat_id=None))
    tg = TelegramChannel("t")  # no chat id on the company: not applicable
    (r,) = await send_digests(sessions, [tg])
    assert r.status == "no_channel" and await _notified(sessions) == set()


@pytest.mark.db
async def test_expired_tender_is_not_sent(
    scored: dict[str, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with sessions() as s, s.begin():
        await s.execute(
            update(Tender)
            .where(Tender.id == scored["DEMO-L-01"])
            .values(bid_deadline=datetime.now(UTC) - timedelta(hours=1))
        )
        await s.execute(
            update(Tender)
            .where(Tender.id == scored["DEMO-L-02"])
            .values(status=TenderStatus.CLOSED)
        )
    ch = FakeChannel()
    (r,) = await send_digests(sessions, [ch])
    assert r.items == 1 and "LAN cabling" in ch.sent[0][1].text
