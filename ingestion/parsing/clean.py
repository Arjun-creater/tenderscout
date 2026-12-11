"""Text cleanup applied between parsing and chunking."""

import re
from collections import Counter

from ingestion.parsing.types import ParsedPage

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SPACES = re.compile(r"[ \t\u00a0]+")  # incl. no-break space
_DIGITS = re.compile(r"\d+")


def normalize_block(text: str) -> str:
    """Join a PDF text block into one paragraph.

    PDFs store visual lines, so a sentence arrives as "the bidder shall\\nsubmit".
    Joining lines inside a block (blocks are already paragraph-sized) gives the
    embedder and the LLM real sentences. Words split as "experi-\\nence" are rejoined.
    """
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = text.replace("\n", " ")
    return _SPACES.sub(" ", text).strip()


def _signature(block: str) -> str:
    # "Page 3 of 40" and "Page 4 of 40" must count as the same footer.
    return _DIGITS.sub("#", block.lower()).strip()


def strip_repeating_blocks(
    pages: list[ParsedPage], edge: int = 2, min_ratio: float = 0.6, min_pages: int = 3
) -> list[ParsedPage]:
    """Remove headers/footers: blocks near the top/bottom that repeat on most pages.

    Without this, "GeM Bid No: ... | Page 3 of 40" lands in every chunk, makes all
    chunks look alike to the embedder and wastes LLM context.
    """
    if len(pages) < min_pages:
        return pages
    counts: Counter[str] = Counter()
    for page in pages:
        edges = page.blocks[:edge] + page.blocks[-edge:]
        counts.update({_signature(b) for b in edges})
    threshold = max(2, int(len(pages) * min_ratio))
    repeated = {sig for sig, n in counts.items() if n >= threshold}
    if not repeated:
        return pages

    cleaned = []
    for page in pages:
        n = len(page.blocks)
        keep = [
            b
            for i, b in enumerate(page.blocks)
            if not ((i < edge or i >= n - edge) and _signature(b) in repeated)
        ]
        cleaned.append(ParsedPage(page.number, keep, page.tables, page.is_ocr))
    return cleaned
