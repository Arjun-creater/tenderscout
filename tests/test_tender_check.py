"""The "does this look like a tender?" gate (ingestion/tender_check.py).

Pure text checks: no DB, no OCR. The fixture tenders must pass and ordinary
documents must not; tests/test_ingest_pipeline.py covers the pipeline wiring.
"""

from collections.abc import Callable

import pytest

from db.models.enums import TenderDocKind
from ingestion.parsing.ocr import FakeOcr
from ingestion.parsing.pdf import parse_pdf
from ingestion.parsing.types import ParsedDocument, ParsedPage
from ingestion.tender_check import check_tender

Load = Callable[[str], bytes]


def _doc(*pages: str, tables: list[str] | None = None) -> ParsedDocument:
    return ParsedDocument(
        [
            ParsedPage(number=i, blocks=[text], tables=tables or [])
            for i, text in enumerate(pages, 1)
        ]
    )


RESUME = _doc(
    "Curriculum Vitae. Rahul Verma, Software Engineer, Pune.",
    "Experience: 5 years building web applications in Python and Django. "
    "Education: B.Tech, Computer Science. Skills: SQL, Docker, React. Hobbies: cricket.",
)
INVOICE = _doc(
    "Tax Invoice No. 2041. Bill to: Mehta Traders. GSTIN 27ABCDE1234F1Z5.",
    "Item: LED bulbs, 200 units, Rs. 90 each. Total amount payable: Rs. 21,240 incl. GST.",
)


# What Tesseract reads from the scanned fixture's image page (see make_fixtures.py).
SCANNED_PAGE = "SPECIAL CONDITIONS OF CONTRACT\nThe supplier shall provide onsite warranty."


@pytest.mark.parametrize("name", ["text_tender.pdf", "table_tender.pdf", "scanned_tender.pdf"])
def test_fixture_tenders_pass(fixture_pdf: Load, name: str) -> None:
    result = check_tender(parse_pdf(fixture_pdf(name), FakeOcr(SCANNED_PAGE)))
    assert result.ok, result
    assert result.reason is None


def test_fixture_corrigendum_passes_as_a_corrigendum(fixture_pdf: Load) -> None:
    doc = parse_pdf(fixture_pdf("corrigendum_1.pdf"), FakeOcr())
    assert check_tender(doc, TenderDocKind.CORRIGENDUM).ok


@pytest.mark.parametrize("doc", [RESUME, INVOICE], ids=["resume", "invoice"])
def test_ordinary_documents_are_rejected_with_a_reason(doc: ParsedDocument) -> None:
    result = check_tender(doc)
    assert not result.ok
    assert result.reason is not None
    assert "doesn't look like a tender document" in result.reason
    assert "Analyse anyway" in result.reason


def test_groups_are_counted_not_words() -> None:
    # "bid" a hundred times is still one kind of evidence.
    assert not check_tender(_doc("bid " * 100)).ok


def test_a_main_document_must_be_a_notice() -> None:
    # Eligibility, EMD and a scope of work, but nobody is invited to bid:
    # reads like a contract, not a tender.
    contract = _doc(
        "Eligibility of the parties. Security deposit of Rs. 50,000. Scope of work: annual "
        "maintenance. Due date for payment: the 5th of each month."
    )
    result = check_tender(contract)
    assert "notice" not in result.found
    assert not result.ok


def test_short_real_world_wording_passes() -> None:
    # The way GeM bid documents actually phrase it, no textbook terms.
    gem = _doc(
        "Bid Document. Bid End Date/Time: 12-01-2027 15:00:00. "
        "EMD Detail: Required. Bidder Turnover: Not required for MSEs. "
        "Buyer: Ministry of Railways."
    )
    assert check_tender(gem).ok


def test_hindi_tender_terms_count() -> None:
    hindi = _doc("निविदा सूचना। बयाना राशि: 50,000 रुपये। पात्रता मानदंड नीचे दिए गए हैं।")
    result = check_tender(hindi)
    assert result.found == ("notice", "security", "eligibility")
    assert result.ok


def test_follow_up_documents_need_less_evidence() -> None:
    corrigendum = _doc("Corrigendum 1: extension of due date to 20 January 2027.")
    boq = _doc("Bill of Quantities", tables=["|Item description|Qty|Unit rate|\n|---|---|---|"])
    assert check_tender(corrigendum, TenderDocKind.CORRIGENDUM).ok
    assert check_tender(boq, TenderDocKind.BOQ).ok
    assert not check_tender(RESUME, TenderDocKind.ANNEXURE).ok


def test_reads_tables_too() -> None:
    only_tables = _doc(
        "",
        tables=[
            "|Tender ID|EMD|Eligibility|Bid submission|\n|---|---|---|---|\n|T1|5000|Yes|1 Jan|"
        ],
    )
    assert check_tender(only_tables).ok
