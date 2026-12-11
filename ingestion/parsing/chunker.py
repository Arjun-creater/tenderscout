"""Page-aware chunking.

Rules:
- Text is packed paragraph by paragraph into chunks of ~target tokens, flowing
  across page boundaries; each chunk records the first and last page it covers.
- Consecutive text chunks overlap by ~overlap tokens (whole trailing paragraphs
  when they fit), so a clause split across a boundary is still retrievable whole.
- Citations need exact pages, so chunks prefer to end at a page break once they
  hold at least `target // 4` tokens (no overlap across such a break). A chunk
  that still spans pages gets inline "[page N]" markers, so the LLM can cite
  the precise page of each clause, not "pages 3-4".
- Every table is its own chunk and is never split mid-row. Eligibility criteria
  ("Average annual turnover >= Rs 2 crore") very often live in tables; half a
  table loses the meaning. Oversized tables are split by rows with the header
  repeated in each part.
"""

import math
import re
from dataclasses import dataclass

from db.models.enums import ChunkKind
from ingestion.parsing.types import Chunk, ParsedDocument


def estimate_tokens(text: str) -> int:
    """Cheap token estimate, no tokenizer download.

    ~4 chars/token for English, ~2 for Devanagari (Hindi tokenizes less
    efficiently). Chunk size only needs to be roughly right: the limit that
    matters (bge-m3's 8192 tokens) is 10x our target.
    """
    non_ascii = sum(1 for c in text if ord(c) > 127)
    return max(1, math.ceil((len(text) - non_ascii) / 4 + non_ascii / 2))


@dataclass
class _Unit:
    page: int
    text: str
    is_ocr: bool
    tokens: int


_SENTENCE_END = re.compile(r"(?<=[.;:?!।])\s+")  # "।" = Devanagari full stop


def _split_long(text: str, max_tokens: int) -> list[str]:
    """Split one oversized paragraph at sentence ends, falling back to words."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        if estimate_tokens(sentence) > max_tokens:
            words = sentence.split()
            sentence_parts, buf = [], ""
            for w in words:
                if buf and estimate_tokens(buf + " " + w) > max_tokens:
                    sentence_parts.append(buf)
                    buf = w
                else:
                    buf = f"{buf} {w}".strip()
            if buf:
                sentence_parts.append(buf)
        else:
            sentence_parts = [sentence]
        for part in sentence_parts:
            if current and estimate_tokens(current + " " + part) > max_tokens:
                pieces.append(current)
                current = part
            else:
                current = f"{current} {part}".strip()
    if current:
        pieces.append(current)
    return pieces


def _text_units(doc: ParsedDocument, target: int) -> list[_Unit]:
    units = []
    for page in doc.pages:
        for block in page.blocks:
            for piece in _split_long(block, target) if estimate_tokens(block) > target else [block]:
                units.append(_Unit(page.number, piece, page.is_ocr, estimate_tokens(piece)))
    return units


def _tail(text: str, budget: int) -> str:
    """Trailing sentences of `text` within `budget` tokens (trailing words if
    even the last sentence is too long)."""
    sentences = _SENTENCE_END.split(text)
    tail: list[str] = []
    for sentence in reversed(sentences):
        if estimate_tokens(" ".join([sentence, *tail])) > budget:
            break
        tail.insert(0, sentence)
    if tail:
        return " ".join(tail)
    words: list[str] = []
    for word in reversed(text.split()):
        if estimate_tokens(" ".join([word, *words])) > budget:
            break
        words.insert(0, word)
    return " ".join(words)


def _overlap_units(group: list[_Unit], overlap: int) -> list[_Unit]:
    """Trailing whole paragraphs that fit in the overlap budget; if even the last
    paragraph is too big (common for long clauses), its trailing sentences."""
    carry: list[_Unit] = []
    carried = 0
    for prev in reversed(group):
        if carried + prev.tokens > overlap:
            break
        carry.insert(0, prev)
        carried += prev.tokens
    if not carry and overlap > 0:
        last = group[-1]
        if tail := _tail(last.text, overlap):
            carry = [_Unit(last.page, tail, last.is_ocr, estimate_tokens(tail))]
    return carry


def _pack_text(units: list[_Unit], target: int, overlap: int) -> list[list[_Unit]]:
    groups: list[list[_Unit]] = []
    current: list[_Unit] = []
    size = 0
    new_in_current = 0  # units not carried over as overlap
    min_tokens = target // 4
    for unit in units:
        if current and new_in_current and unit.page != current[-1].page and size >= min_tokens:
            groups.append(current)  # clean page break: no overlap carried across it
            current, size, new_in_current = [], 0, 0
        elif current and new_in_current and size + unit.tokens > target:
            groups.append(current)
            carry = _overlap_units(current, overlap)
            current, size, new_in_current = carry, sum(u.tokens for u in carry), 0
        current.append(unit)
        size += unit.tokens
        new_in_current += 1
    if current and new_in_current:
        groups.append(current)
    return groups


def _join_with_page_markers(group: list[_Unit]) -> str:
    if group[0].page == group[-1].page:
        return "\n\n".join(u.text for u in group)
    parts: list[str] = []
    page = None
    for u in group:
        if u.page != page:
            parts.append(f"[page {u.page}]")
            page = u.page
        parts.append(u.text)
    return "\n\n".join(parts)


def _split_table(md: str, target: int) -> list[str]:
    if estimate_tokens(md) <= target * 1.5:  # small overshoot beats splitting a table
        return [md]
    lines = md.splitlines()
    header, rows = lines[:2], lines[2:]  # "| a | b |" + "|---|---|"
    parts, buf = [], list(header)
    for row in rows:
        if len(buf) > 2 and estimate_tokens("\n".join([*buf, row])) > target:
            parts.append("\n".join(buf))
            buf = list(header)
        buf.append(row)
    if len(buf) > 2:
        parts.append("\n".join(buf))
    return parts


def chunk_document(doc: ParsedDocument, target: int = 800, overlap: int = 120) -> list[Chunk]:
    # (sort key, chunk) so text and table chunks end up in reading order by page.
    keyed: list[tuple[tuple[int, int, int], Chunk]] = []

    for seq, group in enumerate(_pack_text(_text_units(doc, target), target, overlap)):
        text = _join_with_page_markers(group)
        chunk = Chunk(
            index=-1,
            text=text,
            page_start=group[0].page,
            page_end=group[-1].page,
            kind=ChunkKind.TEXT,
            token_count=estimate_tokens(text),
            is_ocr=any(u.is_ocr for u in group),
        )
        keyed.append(((chunk.page_start, 0, seq), chunk))

    seq = 0
    for page in doc.pages:
        for table in page.tables:
            for part in _split_table(table, target):
                chunk = Chunk(
                    index=-1,
                    text=part,
                    page_start=page.number,
                    page_end=page.number,
                    kind=ChunkKind.TABLE,
                    token_count=estimate_tokens(part),
                    is_ocr=page.is_ocr,
                )
                keyed.append(((page.number, 1, seq), chunk))
                seq += 1

    chunks = [c for _, c in sorted(keyed, key=lambda kc: kc[0])]
    for i, c in enumerate(chunks):
        c.index = i
    return chunks
