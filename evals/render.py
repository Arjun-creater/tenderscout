"""Render the eval tenders' YAML into PDFs: evals/dataset/pdfs/<id>/<kind>.pdf.

Same techniques as tests/fixtures/make_fixtures.py: a repeating header and
footer (which the parser must strip), ruled tables (what PyMuPDF's
find_tables detects), and "scanned" pages that are only a bitmap, so the
pipeline must OCR them. Rendering is deterministic: same YAML, same PDF text.
"""

from pathlib import Path

import pymupdf

from evals.schema import DATASET, Page, TenderDocument, TenderLabel

A4 = pymupdf.paper_rect("a4")
MARGIN = 56
BOTTOM = A4.height - 60  # keep clear of the footer
FONT = "helv"  # Base-14 Helvetica: Latin only, so the text says "Rs." rather than ₹
ROW_PAD = 6


class LayoutError(Exception):
    """A page's blocks don't fit on one A4 page."""


def pdf_path(tender_id: str, kind: str, root: Path = DATASET) -> Path:
    return root / "pdfs" / tender_id / f"{kind}.pdf"


def _textbox(page: pymupdf.Page, rect: pymupdf.Rect, text: str, size: float, bold: bool) -> float:
    """Write text into rect; return the height used."""
    spare = page.insert_textbox(rect, text, fontsize=size, fontname="hebo" if bold else FONT)
    if spare < 0:
        raise LayoutError(f"text does not fit: {text[:60]!r}")
    return float(rect.height - spare)


def _row_height(cells: list[str], widths: list[int], size: float) -> float:
    """Height a table row needs: its tallest cell, measured on a scratch page."""
    scratch = pymupdf.open()
    page = scratch.new_page(width=A4.width, height=A4.height)
    tallest = 0.0
    for text, w in zip(cells, widths, strict=True):
        rect = pymupdf.Rect(0, 0, w - 8, 400)
        tallest = max(tallest, rect.height - page.insert_textbox(rect, text, fontsize=size))
    return tallest + 2 * ROW_PAD


def _table(page: pymupdf.Page, top: float, widths: list[int], rows: list[list[str]]) -> float:
    size = 9.0
    y = top
    for r, row in enumerate(rows):
        h = _row_height(row, widths, size)
        x = float(MARGIN)
        for cell, w in zip(row, widths, strict=True):
            rect = pymupdf.Rect(x, y, x + w, y + h)
            page.draw_rect(rect, color=(0, 0, 0), width=0.7)
            inner = pymupdf.Rect(rect.x0 + 4, rect.y0 + ROW_PAD - 2, rect.x1 - 4, rect.y1)
            page.insert_textbox(inner, cell, fontsize=size, fontname="hebo" if r == 0 else FONT)
            x += w
        y += h
    return y


def _blocks(page: pymupdf.Page, spec: Page, size: float) -> None:
    y = 70.0
    for b in spec.blocks:
        if b.type == "table":
            y = _table(page, y, b.widths, b.rows) + 14
        else:
            heading = b.type == "heading"
            rect = pymupdf.Rect(MARGIN, y, A4.width - MARGIN, BOTTOM)
            y += _textbox(page, rect, b.text, size + (1 if heading else 0), heading) + 10
        if y > BOTTOM:
            raise LayoutError(f"page overflows at block {b.text[:40] or b.rows[:1]!r}")


def _header_footer(page: pymupdf.Page, header: str, n: int, total: int) -> None:
    page.insert_text((MARGIN, 40), header, fontsize=8, fontname=FONT)
    page.insert_text((A4.width / 2 - 25, A4.height - 30), f"Page {n} of {total}", fontsize=8)


def render_document(tender: TenderLabel, doc: TenderDocument) -> bytes:
    header = f"{tender.id} | {tender.organization} | {tender.title}"[:110]
    out = pymupdf.open()
    total = len(doc.pages)
    for n, spec in enumerate(doc.pages, start=1):
        if spec.scanned:
            # A scan: draw the page on a scratch document, keep only its bitmap.
            scratch = pymupdf.open()
            sp = scratch.new_page(width=A4.width, height=A4.height)
            _header_footer(sp, header, n, total)
            _blocks(sp, spec, size=12)  # a little larger, as scans usually are legible print
            png = sp.get_pixmap(dpi=200).tobytes("png")
            page = out.new_page(width=A4.width, height=A4.height)
            page.insert_image(page.rect, stream=png)
        else:
            page = out.new_page(width=A4.width, height=A4.height)
            _header_footer(page, header, n, total)
            _blocks(page, spec, size=10.5)
    # Fixed metadata (no creation time), so re-rendering doesn't churn the committed PDFs.
    out.set_metadata({"producer": "TenderScout evals", "creator": "evals/render.py"})
    data: bytes = out.tobytes(garbage=4, deflate=True, no_new_id=True)
    return data


def render_tender(tender: TenderLabel, root: Path = DATASET) -> list[Path]:
    paths = []
    for doc in tender.documents:
        path = pdf_path(tender.id, doc.kind, root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(render_document(tender, doc))
        paths.append(path)
    return paths
