"""PDF parsing on the fixture PDFs. Fake OCR, so no Tesseract needed."""

from collections.abc import Callable
from pathlib import Path

import pytest

from ingestion.parsing.clean import normalize_block, strip_repeating_blocks
from ingestion.parsing.ocr import FakeOcr
from ingestion.parsing.pdf import PdfParseError, parse_pdf
from ingestion.parsing.types import ParsedPage

Load = Callable[[str], bytes]


def _all_text(page: ParsedPage) -> str:
    return " ".join(page.blocks)


def test_text_pdf_keeps_1_based_page_numbers(fixture_pdf: Load) -> None:
    doc = parse_pdf(fixture_pdf("text_tender.pdf"), FakeOcr())
    assert [p.number for p in doc.pages] == [1, 2, 3, 4]
    assert "average annual turnover" in _all_text(doc.pages[1]).lower()  # clause 2.1 on page 2
    assert "Earnest Money Deposit" in _all_text(doc.pages[2])
    assert doc.ocr_page_count == 0


def test_repeating_header_and_footer_removed(fixture_pdf: Load) -> None:
    doc = parse_pdf(fixture_pdf("text_tender.pdf"), FakeOcr())
    for page in doc.pages:
        text = _all_text(page)
        assert "GeM Bid No" not in text
        assert f"Page {page.number} of 4" not in text


def test_only_pages_without_text_layer_are_ocrd(fixture_pdf: Load) -> None:
    ocr = FakeOcr("WARRANTY CLAUSE FROM SCAN")
    doc = parse_pdf(fixture_pdf("scanned_tender.pdf"), ocr)

    assert ocr.calls == 1
    assert [p.is_ocr for p in doc.pages] == [False, True, False]
    assert doc.pages[1].blocks == ["WARRANTY CLAUSE FROM SCAN"]
    assert doc.ocr_page_count == 1


def test_scanned_page_is_empty_without_ocr_engine(fixture_pdf: Load) -> None:
    doc = parse_pdf(fixture_pdf("scanned_tender.pdf"), ocr=None)
    assert doc.pages[1].blocks == []
    assert not doc.pages[1].is_ocr


def test_tables_extracted_as_markdown_without_duplicating_text(fixture_pdf: Load) -> None:
    doc = parse_pdf(fixture_pdf("table_tender.pdf"), FakeOcr())

    criteria, boq = doc.pages[0].tables[0], doc.pages[1].tables[0]
    assert criteria.splitlines()[0] == "|S.No|Criterion|Requirement|"
    assert "|1|Average annual turnover|Rs. 2 Crore (last 3 financial years)|" in criteria
    assert "|2|UPS 1 kVA with 30 min backup|120|Nos|" in boq
    # Cell text must not also appear as loose paragraphs.
    assert "Rs. 2 Crore" not in _all_text(doc.pages[0])
    assert "PRE-QUALIFICATION CRITERIA" in _all_text(doc.pages[0])


def test_wrapped_table_cell_reads_as_plain_text() -> None:
    # An eval tender whose criteria table wraps a cell onto two lines.
    data = (Path(__file__).parents[1] / "evals/dataset/pdfs/T07/annexure.pdf").read_bytes()
    table = parse_pdf(data, FakeOcr()).pages[0].tables[0]
    assert "<br>" not in table
    assert "minimum INR 1.00 Crore" in table


@pytest.mark.parametrize("data", [b"%PDF-1.7 this is not really a pdf", b"", b"hello"])
def test_unreadable_pdf_raises_parse_error(data: bytes) -> None:
    with pytest.raises(PdfParseError):
        parse_pdf(data, FakeOcr())


def test_normalize_block_joins_lines_and_hyphenation() -> None:
    raw = "The bidder shall have experi-\nence of three\nyears.\u00a0 Done"
    assert normalize_block(raw) == "The bidder shall have experience of three years. Done"


def test_strip_repeating_blocks_ignores_changing_page_numbers() -> None:
    topics = ["scope", "eligibility", "EMD", "penalty", "warranty"]
    pages = [
        ParsedPage(n, ["Tender XYZ", f"Section {n}: {topic}", f"Page {n} of 5"])
        for n, topic in enumerate(topics, start=1)
    ]
    cleaned = strip_repeating_blocks(pages)
    # Header and footer go ("Page 1 of 5" matches "Page 2 of 5"); the section
    # headings stay because their words differ, not just their numbers.
    assert [p.blocks for p in cleaned] == [
        [f"Section {n}: {topic}"] for n, topic in enumerate(topics, start=1)
    ]


def test_strip_repeating_blocks_leaves_short_documents_alone() -> None:
    pages = [ParsedPage(1, ["Same"]), ParsedPage(2, ["Same"])]
    assert strip_repeating_blocks(pages) == pages
