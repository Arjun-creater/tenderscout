"""OCR behind an interface, so parsing tests don't need Tesseract installed."""

import io
from typing import Protocol

import pytesseract
from PIL import Image


class OcrEngine(Protocol):
    def image_to_text(self, png: bytes) -> str: ...


class TesseractOcr:
    """Tesseract via pytesseract (the `tesseract` binary must be on PATH).

    Uses the requested languages that are actually installed, so a dev machine
    with only `eng` still works; the Docker image installs `eng` + `hin`.
    """

    def __init__(self, languages: str = "eng+hin") -> None:
        installed = set(pytesseract.get_languages(config=""))
        usable = [lang for lang in languages.split("+") if lang in installed]
        if not usable:
            raise RuntimeError(f"none of the OCR languages {languages!r} are installed")
        self.lang = "+".join(usable)

    def image_to_text(self, png: bytes) -> str:
        with Image.open(io.BytesIO(png)) as img:
            # psm 3: fully automatic page segmentation, right for whole scanned pages.
            return str(pytesseract.image_to_string(img, lang=self.lang, config="--psm 3"))


class FakeOcr:
    """Returns canned text and records how many pages were sent to OCR."""

    def __init__(self, text: str = "OCR TEXT") -> None:
        self.text = text
        self.calls = 0

    def image_to_text(self, png: bytes) -> str:
        self.calls += 1
        return self.text
