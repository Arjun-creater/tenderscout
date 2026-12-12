"""Where a digest goes: Telegram (Bot API) and email (SMTP), behind one interface.

Both are plain HTTP / SMTP calls to services the company opted into; tests
use FakeChannel. Error messages never include the Telegram URL, because the
bot token is part of it (`/bot<token>/sendMessage`) and errors end up in logs
and audit_log.
"""

import asyncio
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Protocol

import httpx

from notifications.digest_format import Digest


class NotifyError(Exception):
    pass


@dataclass(frozen=True)
class Recipient:
    company_name: str
    telegram_chat_id: str | None
    email: str | None


class Channel(Protocol):
    name: str

    def accepts(self, to: Recipient) -> bool: ...

    async def send(self, to: Recipient, digest: Digest) -> None: ...


class TelegramChannel:
    name = "telegram"
    API = "https://api.telegram.org"

    def __init__(self, token: str, *, client: httpx.AsyncClient | None = None) -> None:
        self._token = token
        self._client = client

    def accepts(self, to: Recipient) -> bool:
        return bool(to.telegram_chat_id)

    async def send(self, to: Recipient, digest: Digest) -> None:
        payload = {
            "chat_id": to.telegram_chat_id,
            "text": digest.telegram_html,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        url = f"{self.API}/bot{self._token}/sendMessage"
        try:
            if self._client is not None:
                r = await self._client.post(url, json=payload, timeout=20)
            else:
                async with httpx.AsyncClient() as client:
                    r = await client.post(url, json=payload, timeout=20)
        except httpx.HTTPError as exc:
            raise NotifyError(f"Telegram unreachable ({type(exc).__name__})") from None
        if r.status_code != 200 or not r.json().get("ok"):
            # Telegram's own description ("chat not found") is safe and useful.
            desc = (
                r.json().get("description", "")
                if r.headers.get("content-type", "").startswith("application/json")
                else ""
            )
            raise NotifyError(f"Telegram API error {r.status_code}: {desc}"[:300])


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str | None
    password: str | None
    starttls: bool
    sender: str


class EmailChannel:
    name = "email"

    def __init__(self, cfg: SmtpConfig) -> None:
        self._cfg = cfg

    def accepts(self, to: Recipient) -> bool:
        return bool(to.email)

    def _message(self, to: Recipient, digest: Digest) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = digest.subject
        msg["From"] = self._cfg.sender
        msg["To"] = to.email or ""
        msg.set_content(digest.text)
        msg.add_alternative(digest.html, subtype="html")
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        with smtplib.SMTP(self._cfg.host, self._cfg.port, timeout=20) as smtp:
            if self._cfg.starttls:
                smtp.starttls()
            if self._cfg.username and self._cfg.password:
                smtp.login(self._cfg.username, self._cfg.password)
            smtp.send_message(msg)

    async def send(self, to: Recipient, digest: Digest) -> None:
        try:
            # smtplib is blocking: run it in a thread so the event loop stays free.
            await asyncio.to_thread(self._send_sync, self._message(to, digest))
        except (smtplib.SMTPException, OSError) as exc:
            raise NotifyError(f"SMTP error ({type(exc).__name__}: {exc})"[:300]) from None


@dataclass
class FakeChannel:
    name: str = "fake"
    fail: bool = False
    sent: list[tuple[Recipient, Digest]] = field(default_factory=list)

    def accepts(self, to: Recipient) -> bool:
        return True

    async def send(self, to: Recipient, digest: Digest) -> None:
        if self.fail:
            raise NotifyError("fake outage")
        self.sent.append((to, digest))
