"""Real OCR on the scanned fixture. Runs where Tesseract is installed (the
worker image: `make test-docker`); skipped elsewhere."""

import shutil
from collections.abc import Callable

import pytest

from ingestion.parsing.ocr import TesseractOcr
from ingestion.parsing.pdf import parse_pdf

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


def test_tesseract_reads_the_image_only_page(fixture_pdf: Callable[[str], bytes]) -> None:
    doc = parse_pdf(fixture_pdf("scanned_tender.pdf"), TesseractOcr("eng+hin"))

    assert [p.is_ocr for p in doc.pages] == [False, True, False]
    text = " ".join(doc.pages[1].blocks).lower()
    assert "warranty" in text
    assert "three years" in text
