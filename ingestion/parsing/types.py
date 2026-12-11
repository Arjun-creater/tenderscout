"""Plain data passed between parse -> clean -> chunk. No DB, no I/O."""

from dataclasses import dataclass, field

from db.models.enums import ChunkKind


@dataclass
class ParsedPage:
    number: int  # 1-based, as shown in a PDF viewer; it ends up in citations
    blocks: list[str]  # paragraphs in reading order (tables excluded)
    tables: list[str] = field(default_factory=list)  # each table as Markdown
    is_ocr: bool = False


@dataclass
class ParsedDocument:
    pages: list[ParsedPage]

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def ocr_page_count(self) -> int:
        return sum(p.is_ocr for p in self.pages)


@dataclass
class Chunk:
    index: int
    text: str
    page_start: int
    page_end: int
    kind: ChunkKind
    token_count: int
    is_ocr: bool
