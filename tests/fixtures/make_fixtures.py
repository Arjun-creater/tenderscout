"""Generate the fixture PDFs used by the ingestion tests.

    uv run python tests/fixtures/make_fixtures.py

The PDFs are committed too; this script documents exactly what is in them and
lets anyone regenerate them. All content is synthetic (no real tender).

- text_tender.pdf     4 pages of clauses + repeating header/footer
- table_tender.pdf    a qualification-criteria table and a BoQ table (ruled grids)
- scanned_tender.pdf  page 2 is an image with no text layer -> must be OCR'd
- corrigendum_1.pdf   amends text_tender: new deadline, lower turnover threshold
"""

from pathlib import Path

import pymupdf

OUT = Path(__file__).parent
A4 = pymupdf.paper_rect("a4")
MARGIN = 56
HEADER = "GeM Bid No: GEM/2026/B/1234567 | Supply of Desktop Computers"


def _paragraphs(page: pymupdf.Page, paras: list[str], top: float = 110) -> float:
    y = top
    for text in paras:
        rect = pymupdf.Rect(MARGIN, y, A4.width - MARGIN, y + 200)
        # insert_textbox returns the unused height; use it to place the next paragraph.
        spare = page.insert_textbox(rect, text, fontsize=11, fontname="helv")
        y = rect.y1 - spare + 14  # gap between paragraphs -> separate text blocks
    return y


def _header_footer(page: pymupdf.Page, n: int, total: int) -> None:
    page.insert_text((MARGIN, 40), HEADER, fontsize=9)
    page.insert_text((A4.width / 2 - 30, A4.height - 30), f"Page {n} of {total}", fontsize=9)


TEXT_PAGES = [
    [
        "SECTION 1: INSTRUCTIONS TO BIDDERS",
        "1.1 The Buyer invites online bids from eligible Micro and Small Enterprises for the "
        "supply, installation and commissioning of 120 desktop computers at district offices.",
        "1.2 Bids shall be submitted only through the portal. Physical bids will not be accepted "
        "under any circumstances.",
    ],
    [
        "SECTION 2: ELIGIBILITY CRITERIA",
        "2.1 Minimum average annual turnover of the bidder during the last three financial years "
        "shall be Rs. 50 Lakhs. Audited balance sheets must be uploaded as proof.",
        "2.2 The bidder must have successfully completed at least two similar supply orders of "
        "value not less than Rs. 20 Lakhs each for any Central or State Government department "
        "or PSU during the last three years.",
        "2.3 The bidder must hold a valid ISO 9001 certificate and a valid GST registration.",
    ],
    [
        "SECTION 3: EARNEST MONEY DEPOSIT",
        "3.1 Earnest Money Deposit of Rs. 1,00,000 shall be furnished. Micro and Small Enterprises "
        "registered with Udyam are exempted from EMD on submission of a valid certificate.",
        "3.2 Performance Security of 5% of the contract value shall be submitted within 15 days of "
        "the award of contract.",
    ],
    [
        "SECTION 4: PENALTY AND TERMINATION",
        "4.1 Liquidated damages at 0.5% of the order value per week of delay, subject to a "
        "maximum of 10%, shall be levied for delayed delivery.",
        "4.2 The Buyer may terminate the contract without compensation if the bidder fails to "
        "complete installation within 60 days of the order.",
    ],
]


def make_text_tender() -> None:
    doc = pymupdf.open()
    for i, paras in enumerate(TEXT_PAGES, start=1):
        page = doc.new_page(width=A4.width, height=A4.height)
        _header_footer(page, i, len(TEXT_PAGES))
        _paragraphs(page, paras)
    doc.save(OUT / "text_tender.pdf", garbage=4, deflate=True)


def _table(page: pymupdf.Page, top: float, widths: list[float], rows: list[list[str]]) -> float:
    """Draw a fully ruled table (what find_tables detects most reliably)."""
    row_h = 24
    x0 = MARGIN
    xs: list[float] = [x0]
    for w in widths:
        xs.append(xs[-1] + w)
    for r, row in enumerate(rows):
        y = top + r * row_h
        for c, cell in enumerate(row):
            rect = pymupdf.Rect(xs[c], y, xs[c + 1], y + row_h)
            page.draw_rect(rect, color=(0, 0, 0), width=0.7)
            # Rect + tuple is PyMuPDF rect arithmetic (inset the text), not concatenation.
            page.insert_textbox(rect + (4, 6, -4, 0), cell, fontsize=9, fontname="helv")  # noqa: RUF005
    return top + len(rows) * row_h


def make_table_tender() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=A4.width, height=A4.height)
    y = _paragraphs(
        page,
        [
            "ANNEXURE A: PRE-QUALIFICATION CRITERIA",
            "Bidders must meet every criterion in the table below. Bids not meeting any one "
            "criterion will be rejected at the technical evaluation stage.",
        ],
        top=60,
    )
    _table(
        page,
        y + 10,
        [40, 200, 240],
        [
            ["S.No", "Criterion", "Requirement"],
            ["1", "Average annual turnover", "Rs. 2 Crore (last 3 financial years)"],
            ["2", "Similar work experience", "3 orders of Rs. 40 Lakhs each"],
            ["3", "Certification", "ISO 9001:2015, valid on bid end date"],
            ["4", "Local presence", "Service centre in the state"],
        ],
    )
    page = doc.new_page(width=A4.width, height=A4.height)
    y = _paragraphs(page, ["ANNEXURE B: BILL OF QUANTITIES"], top=60)
    _table(
        page,
        y + 10,
        [40, 260, 80, 100],
        [
            ["Item", "Description", "Qty", "Unit"],
            ["1", "Desktop computer, i5, 16 GB RAM, 512 GB SSD", "120", "Nos"],
            ["2", "UPS 1 kVA with 30 min backup", "120", "Nos"],
            ["3", "Installation and 3-year onsite warranty", "1", "Lot"],
        ],
    )
    doc.save(OUT / "table_tender.pdf", garbage=4, deflate=True)


SCANNED_TEXT = (
    "SPECIAL CONDITIONS OF CONTRACT\n\n"
    "The supplier shall provide onsite warranty for a period of three years.\n\n"
    "Payment will be released within 30 days of successful installation."
)


def make_scanned_tender() -> None:
    doc = pymupdf.open()
    p1 = doc.new_page(width=A4.width, height=A4.height)
    _paragraphs(p1, ["NOTICE INVITING TENDER", "This page has a normal text layer."], top=80)

    # Simulate a scan: render a text page to a bitmap, then place only the bitmap.
    scratch = pymupdf.open()
    sp = scratch.new_page(width=A4.width, height=A4.height)
    sp.insert_textbox(pymupdf.Rect(MARGIN, 80, A4.width - MARGIN, 600), SCANNED_TEXT, fontsize=14)
    png = sp.get_pixmap(dpi=200).tobytes("png")
    p2 = doc.new_page(width=A4.width, height=A4.height)
    p2.insert_image(p2.rect, stream=png)

    p3 = doc.new_page(width=A4.width, height=A4.height)
    _paragraphs(p3, ["ANNEXURE: BID SECURING DECLARATION", "This page is text again."], top=80)
    doc.save(OUT / "scanned_tender.pdf", garbage=4, deflate=True)


def make_corrigendum() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=A4.width, height=A4.height)
    _paragraphs(
        page,
        [
            "CORRIGENDUM No. 1 to " + HEADER,
            "1. The bid end date is extended to 15 January 2027, 15:00 hrs.",
            "2. Clause 2.1 is amended to read: Minimum average annual turnover of the bidder "
            "during the last three financial years shall be Rs. 40 Lakhs.",
            "3. All other terms and conditions remain unchanged.",
        ],
        top=80,
    )
    doc.save(OUT / "corrigendum_1.pdf", garbage=4, deflate=True)


if __name__ == "__main__":
    make_text_tender()
    make_table_tender()
    make_scanned_tender()
    make_corrigendum()
    print("fixtures written to", OUT)
