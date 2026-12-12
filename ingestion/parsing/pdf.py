"""PDF -> ParsedDocument with PyMuPDF; OCR only for pages without a text layer.

This is CPU-bound and synchronous; the async pipeline calls it via to_thread.
"""

import re

import pymupdf

from ingestion.parsing.clean import normalize_block, strip_repeating_blocks
from ingestion.parsing.ocr import OcrEngine
from ingestion.parsing.types import ParsedDocument, ParsedPage

# Silence PyMuPDF's one-time "consider pymupdf_layout" hint: we deliberately use
# the dependency-free 1.x build (see pyproject.toml).
pymupdf.no_recommend_layout()

BR = re.compile(r"<br\s*/?>", re.IGNORECASE)


class PdfParseError(ValueError):
    """The file is not a readable PDF (corrupt, encrypted, ...). Not retryable."""


# Under this many characters of extractable text, a page that contains images is
# treated as scanned. Digital pages have hundreds of chars; scanned ones have 0
# or a stray page number from a stamp.
MIN_TEXT_CHARS = 25
OCR_DPI = 300  # Tesseract's accuracy drops sharply below ~300 dpi


def parse_pdf(data: bytes, ocr: OcrEngine | None) -> ParsedDocument:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PdfParseError(f"cannot open PDF: {exc}") from exc
    if doc.needs_pass:
        raise PdfParseError("PDF is password-protected")

    with doc:
        pages = [_parse_page(doc[i], ocr) for i in range(doc.page_count)]
    return ParsedDocument(pages=strip_repeating_blocks(pages))


def _parse_page(page: pymupdf.Page, ocr: OcrEngine | None) -> ParsedPage:
    number = page.number + 1
    raw_text = page.get_text("text")

    if len(raw_text.strip()) < MIN_TEXT_CHARS and page.get_images():
        if ocr is None:
            return ParsedPage(number, blocks=[], is_ocr=False)
        png = page.get_pixmap(dpi=OCR_DPI).tobytes("png")
        text = ocr.image_to_text(png)
        blocks = [normalize_block(b) for b in text.split("\n\n")]
        return ParsedPage(number, blocks=[b for b in blocks if b], is_ocr=True)

    tables = page.find_tables().tables
    table_rects = [pymupdf.Rect(t.bbox) for t in tables]
    # to_markdown() writes a line wrapped inside a cell as "<br>". Plain spaces
    # keep the cell readable for the LLM and quotable: a model copying the
    # cell writes a space there, and the citation check must find it.
    table_md = [md for t in tables if (md := BR.sub(" ", t.to_markdown()).strip())]

    blocks = []
    # Block tuples: (x0, y0, x1, y1, text, block_no, block_type); type 0 = text.
    for x0, y0, x1, y1, text, _, block_type in page.get_text("blocks", sort=True):
        if block_type != 0:
            continue
        # Text inside a table is already in the table's Markdown; don't duplicate it.
        if any(pymupdf.Rect(x0, y0, x1, y1).intersects(r) for r in table_rects):
            continue
        if cleaned := normalize_block(text):
            blocks.append(cleaned)
    return ParsedPage(number, blocks=blocks, tables=table_md)
