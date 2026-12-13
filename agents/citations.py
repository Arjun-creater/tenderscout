"""Citation validator: is each `source_quote` really on its `source_page`?

LLMs can produce a plausible quote that isn't in the document, or put a real
quote on the wrong page. A bid/no-bid recommendation that cites a fabricated
clause is worse than useless, so every quote is checked against the stored
page text before anything relies on it.

How the check works:
1. Fetch the cited page through get_tender_chunks(pages=[p]), keeping only
   chunks of the cited *document*. Page 1 of a corrigendum and page 1 of the
   main tender are different pages.
2. A chunk spanning pages has "[page N]" markers; keep only the text of page p.
3. Normalise both sides the same way: Unicode NFKC, curly quotes/dashes to
   ASCII, hyphens and the whitespace around them removed (fixes words broken
   across lines), Markdown table pipes and separator rows removed, case-
   folded, whitespace collapsed.
4. The quote must then appear verbatim. A quote with "..." must match each
   part, in order. On a digital page fuzzy matching is deliberately not
   used: the point is to catch "almost the same words", which is exactly
   what a fabricated or paraphrased quote looks like.
5. Except on a page read by OCR (Phase 10b). There the stored text itself
   is noisy ("4.1" read as "4.4", "not less" as "not _ less"), and a model
   that quotes the clean clause would fail step 4 on a clause that is
   really there. So, if the exact match fails and the page was OCR'd, each
   part may match with >= OCR_MIN_SIMILARITY (rapidfuzz partial_ratio:
   character edits, so a paraphrase still fails), AND every number of 4+
   digits in the quote must be on the page exactly. Similarity alone would
   accept "Rs. 3,00,00,000" for "Rs. 30,00,000" (98%); the number check
   doesn't. The match is recorded as "ocr_fuzzy" with its similarity, so
   the UI can show it as a weaker kind of verified.

A failed check flags the item (citation_verified=False); it is not deleted.
The aggregator then refuses to recommend "bid" on it and a person can look.
"""

import asyncio
import re
import unicodedata
import uuid
from collections.abc import Sequence
from typing import Literal, NamedTuple

from rapidfuzz import fuzz

from agents.state import Cited
from agents.tools import McpTools
from mcp_servers.tender_mcp.schemas import ChunkHit

PAGE_MARKER = re.compile(r"\[page (\d+)\]")
BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
ELLIPSIS = re.compile(r"\.{3,}|…")
MIN_QUOTE_CHARS = 12  # "Rs. 50" is on half the pages of a tender; it proves nothing
OCR_MIN_SIMILARITY = 90.0  # percent, per quote part; only on OCR'd pages
# Digit groups: "30,00,000" and "30.00,000" (OCR) are both 3000000.
_DIGIT_SEPARATOR = re.compile(r"(?<=\d)[.,\s](?=\d)")
_LONG_NUMBER = re.compile(r"\d{4,}")

# Typographic variants -> ASCII. Written as escapes so the code shows exactly
# which characters are mapped (they look identical to ASCII in most fonts).
_QUOTES_1 = "\u2018\u2019\u201a\u201b"  # curly / low single quotes
_QUOTES_2 = "\u201c\u201d\u201e"  # curly / low double quotes
_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2212"  # hyphen, nb-hyphen, figure, en, em, minus
_TRANSLATE = str.maketrans(
    {
        **dict.fromkeys(_QUOTES_1, "'"),
        **dict.fromkeys(_QUOTES_2, '"'),
        **dict.fromkeys(_DASHES, "-"),
        **dict.fromkeys("|*`", " "),  # Markdown table pipes and emphasis
    }
)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = PAGE_MARKER.sub(" ", t)
    t = BR.sub(" ", t)  # line breaks inside Markdown table cells (chunks parsed before the fix)
    t = t.translate(_TRANSLATE)
    t = re.sub(r"\s*-+\s*", "", t)  # "half-\nyearly", "half - yearly", "---" separators
    t = t.casefold()
    return re.sub(r"\s+", " ", t).strip()


def page_slice(text: str, page_start: int, page_end: int, page: int) -> str:
    """The part of a chunk's text that is on `page`."""
    if page_start == page_end:
        return text if page == page_start else ""
    parts = PAGE_MARKER.split(text)  # [before, n1, text1, n2, text2, ...]
    out = [parts[0]] if page == page_start and parts[0].strip() else []
    out += [seg for num, seg in zip(parts[1::2], parts[2::2], strict=True) if int(num) == page]
    return "\n".join(out)


def quote_in_text(quote: str, text: str) -> bool:
    haystack = normalize(text)
    segments = [s for s in (normalize(p) for p in ELLIPSIS.split(quote)) if s]
    if not segments or sum(len(s) for s in segments) < MIN_QUOTE_CHARS:
        return False
    pos = 0
    for seg in segments:
        found = haystack.find(seg, pos)
        if found < 0:
            return False
        pos = found + len(seg)
    return True


class Match(NamedTuple):
    verified: bool
    kind: Literal["exact", "ocr_fuzzy"] | None = None
    similarity: float | None = None  # percent, for "ocr_fuzzy"


def _segments(quote: str) -> list[str]:
    return [s for s in (normalize(p) for p in ELLIPSIS.split(quote)) if s]


def long_numbers(text: str) -> set[str]:
    return set(_LONG_NUMBER.findall(_DIGIT_SEPARATOR.sub("", normalize(text))))


def fuzzy_quote_in_text(quote: str, text: str) -> float | None:
    """For OCR'd text: the lowest part similarity if every part of the quote
    matches in order at >= OCR_MIN_SIMILARITY and no long number differs;
    else None."""
    haystack = normalize(text)
    segments = _segments(quote)
    if not segments or sum(len(s) for s in segments) < MIN_QUOTE_CHARS:
        return None
    if not long_numbers(quote) <= long_numbers(text):
        return None  # an amount or a year that isn't on the page
    pos, worst = 0, 100.0
    for seg in segments:
        m = fuzz.partial_ratio_alignment(seg, haystack[pos:])
        if m is None or m.score < OCR_MIN_SIMILARITY:
            return None
        worst = min(worst, m.score)
        pos += m.dest_end
    return round(worst, 1)


def match_quote(quote: str, text: str, *, ocr: bool) -> Match:
    if quote_in_text(quote, text):
        return Match(True, "exact")
    if ocr and (similarity := fuzzy_quote_in_text(quote, text)) is not None:
        return Match(True, "ocr_fuzzy", similarity)
    return Match(False)


def page_text_from_chunks(chunks: Sequence[ChunkHit], document_id: uuid.UUID, page: int) -> str:
    own = sorted(
        (c for c in chunks if c.document_id == document_id and c.page_start <= page <= c.page_end),
        key=lambda c: c.chunk_index,
    )
    return "\n".join(page_slice(c.text, c.page_start, c.page_end, page) for c in own)


class CitationValidator:
    """Checks quotes of one tender, fetching each distinct page once."""

    def __init__(self, tools: McpTools, tender_id: uuid.UUID, *, node: str) -> None:
        self._tools = tools
        self._tender_id = tender_id
        self._node = node
        self._pages: dict[int, list[ChunkHit]] = {}

    async def _load_pages(self, pages: set[int]) -> None:
        missing = sorted(pages - self._pages.keys())

        async def fetch(page: int) -> tuple[int, list[ChunkHit]]:
            res = await self._tools.get_tender_chunks(
                self._tender_id, pages=[page], top_k=20, node=self._node
            )
            return page, res.chunks

        for page, chunks in await asyncio.gather(*(fetch(p) for p in missing)):
            self._pages[page] = chunks

    async def verify_all[C: Cited](self, items: Sequence[C]) -> list[C]:
        """Return copies of `items` with citation_verified (and how) set."""
        await self._load_pages({i.source_page for i in items if i.source_document_id})
        out = []
        for item in items:
            m = self._check(item)
            update = {
                "citation_verified": m.verified,
                "citation_match": m.kind,
                "citation_similarity": m.similarity,
            }
            out.append(item.model_copy(update=update))
        return out

    def _check(self, item: Cited) -> Match:
        if item.source_document_id is None:
            return Match(False)  # the model cited a chunk we never showed it
        chunks = [
            c
            for c in self._pages.get(item.source_page, [])
            if c.document_id == item.source_document_id
            and c.page_start <= item.source_page <= c.page_end
        ]
        text = page_text_from_chunks(chunks, item.source_document_id, item.source_page)
        if not text:
            return Match(False)
        return match_quote(item.source_quote, text, ocr=any(c.is_ocr for c in chunks))
