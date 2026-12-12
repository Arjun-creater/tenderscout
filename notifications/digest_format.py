"""Turn a company's new matches into a digest: Telegram HTML, email text + HTML.

Pure functions, so the wording and the escaping are unit-tested. Tender
titles come from public portals and may contain <, > or &: everything is
HTML-escaped, or Telegram rejects the message (and an email could render
injected markup).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from html import escape

TELEGRAM_LIMIT = 4096  # characters per message


@dataclass(frozen=True)
class DigestItem:
    tender_id: uuid.UUID
    title: str
    organization: str | None
    value: Decimal | None
    bid_deadline: datetime | None
    score: int
    reason: str | None
    concerns: list[str]


@dataclass(frozen=True)
class Digest:
    subject: str
    text: str
    html: str
    telegram_html: str


def _inr(value: Decimal | None) -> str:
    from agents.nodes.common import inr

    return inr(value) if value else "value not published"


def _days_left(deadline: datetime | None, now: datetime) -> str:
    if deadline is None:
        return "no deadline published"
    days = (deadline - now).days
    return "closes today" if days < 1 else f"{days} days left"


def build_digest(company: str, items: list[DigestItem], *, app_url: str, now: datetime) -> Digest:
    n = len(items)
    noun = "tender" if n == 1 else "tenders"
    subject = f"{n} new {noun} for {company}"

    def link(i: DigestItem) -> str:
        return f"{app_url.rstrip('/')}/tenders/{i.tender_id}"

    text_lines = [f"{subject}\n"]
    html_items = []
    tg_items = []
    for k, i in enumerate(items, start=1):
        meta = " · ".join(
            x for x in (i.organization, _inr(i.value), _days_left(i.bid_deadline, now)) if x
        )
        concerns = f"Check: {'; '.join(i.concerns)}" if i.concerns else ""
        text_lines += [
            f"{k}. [{i.score}] {i.title}",
            f"   {meta}",
            *([f"   {i.reason}"] if i.reason else []),
            *([f"   {concerns}"] if concerns else []),
            f"   {link(i)}",
            "",
        ]
        html_items.append(
            f'<li><b>{i.score}</b> · <a href="{escape(link(i))}">{escape(i.title)}</a><br>'
            f"{escape(meta)}"
            + (f"<br><i>{escape(i.reason)}</i>" if i.reason else "")
            + (f"<br>⚠ {escape(concerns)}" if concerns else "")
            + "</li>"
        )
        tg_items.append(
            f'{k}. <b>{i.score}</b> · <a href="{escape(link(i))}">{escape(i.title)}</a>\n'
            f"{escape(meta)}"
            + (f"\n<i>{escape(i.reason)}</i>" if i.reason else "")
            + (f"\n⚠ {escape(concerns)}" if concerns else "")
        )

    footer = "Scores are an AI first pass. Open a tender to run the full eligibility check."
    text_lines.append(footer)
    html = (
        f"<h3>{escape(subject)}</h3><ol>{''.join(html_items)}</ol>"
        f"<p style='color:#666'>{escape(footer)}</p>"
    )
    header = f"<b>{escape(subject)}</b>\n\n"
    tg = header + "\n\n".join(tg_items)
    if len(tg) > TELEGRAM_LIMIT:  # drop whole items from the end, never cut a tag in half
        kept: list[str] = []
        budget = TELEGRAM_LIMIT - len(header) - 40
        for item in tg_items:
            if sum(len(x) + 2 for x in kept) + len(item) > budget:
                break
            kept.append(item)
        tg = header + "\n\n".join(kept) + f"\n\n…and {n - len(kept)} more by email / in the app."
    return Digest(subject=subject, text="\n".join(text_lines), html=html, telegram_html=tg)
