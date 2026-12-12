"""Output models for tender-mcp. Each becomes the tool's JSON `outputSchema`.

Money is Decimal, which serialises as a string ("150000.00"), so an LLM or
client never sees a float that has silently lost precision.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from db.models.enums import ChunkKind, ParseStatus, TenderDocKind, TenderSource, TenderStatus


class TenderSummary(BaseModel):
    tender_id: uuid.UUID
    source: TenderSource
    source_ref: str = Field(description="The portal's own bid / tender number.")
    title: str
    organization: str | None
    category: str | None
    location: str | None
    value_estimate: Decimal | None = Field(description="Estimated value in INR, if published.")
    emd_amount: Decimal | None = Field(description="Earnest money deposit in INR, if published.")
    bid_deadline: datetime | None
    status: TenderStatus
    document_count: int
    score: float | None = Field(
        None, description="Semantic similarity to the query (0-1); null for keyword-only matches."
    )
    matched_via: list[Literal["semantic", "keyword"]] = Field(default_factory=list)


class SearchTendersResult(BaseModel):
    tenders: list[TenderSummary]


class TenderDocumentInfo(BaseModel):
    document_id: uuid.UUID
    kind: TenderDocKind
    filename: str
    parse_status: ParseStatus
    page_count: int | None
    ocr_page_count: int | None = Field(
        description="Pages read by OCR. Numbers on OCR'd pages deserve extra scrutiny."
    )
    chunk_count: int
    added_at: datetime


class TenderDetail(TenderSummary):
    published_at: datetime | None
    source_url: str | None
    days_to_deadline: int | None = Field(description="Whole days from now; negative if past.")
    corrigendum_count: int
    documents: list[TenderDocumentInfo]


class ChunkHit(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_kind: TenderDocKind = Field(
        description="'corrigendum' chunks override the main document where they conflict."
    )
    filename: str
    chunk_index: int
    page_start: int = Field(description="1-based page number, as shown in a PDF viewer.")
    page_end: int
    kind: ChunkKind = Field(description="'table' chunks are whole Markdown tables.")
    is_ocr: bool
    score: float | None = Field(description="Similarity to the query (0-1); null without a query.")
    text: str = Field(
        description="Chunk text. A chunk spanning pages contains '[page N]' markers: "
        "cite the marker's page for text after it."
    )


class TenderChunksResult(BaseModel):
    tender_id: uuid.UUID
    chunks: list[ChunkHit]


class Corrigendum(BaseModel):
    document_id: uuid.UUID
    filename: str
    added_at: datetime
    parse_status: ParseStatus
    page_count: int | None
    text: str = Field(description="Full extracted text (empty until parsed).")
    truncated: bool = Field(description="True if text was cut at the size limit.")


class CorrigendaResult(BaseModel):
    tender_id: uuid.UUID
    corrigenda: list[Corrigendum] = Field(description="Newest first: later ones take precedence.")


class ScreenedTender(BaseModel):
    tender_id: uuid.UUID
    source: TenderSource
    source_ref: str
    title: str
    organization: str | None
    category: str | None
    location: str | None
    value_estimate: Decimal | None
    bid_deadline: datetime | None
    days_to_deadline: int | None
    similarity: float = Field(description="max(listing_similarity, passage_similarity), 0-1.")
    listing_similarity: float | None = Field(description="Profile vs title/buyer/category.")
    passage_similarity: float | None = Field(description="Profile vs best PDF chunk, if parsed.")
    best_passage: str | None = Field(description="Start of the best-matching chunk (<=600 chars).")
    best_passage_page: int | None


class ScreenResult(BaseModel):
    """The cheap stages of the matching funnel, with the count after each."""

    open_tenders: int = Field(description="Open, deadline not passed: the no-filter baseline.")
    after_filters: int = Field(description="After deadline / state / value / already-seen filters.")
    after_embedding: int = Field(description="Of those, similarity >= min_similarity.")
    candidates: list[ScreenedTender] = Field(description="The top_k most similar, best first.")
