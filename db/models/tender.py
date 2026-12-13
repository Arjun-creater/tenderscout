"""Tender side: listings, their PDFs, and page-aware chunks."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.config import EMBEDDING_DIM
from db.base import Base, IdMixin, TimestampMixin, str_enum
from db.models.company import Money
from db.models.enums import ChunkKind, ParseStatus, TenderDocKind, TenderSource, TenderStatus

if TYPE_CHECKING:
    from db.models.analysis import Analysis, Match


class Tender(IdMixin, TimestampMixin, Base):
    __tablename__ = "tenders"
    # Idempotent ingestion: fetchers upsert on (source, source_ref), so re-running
    # a daily fetch never creates duplicates.
    __table_args__ = (
        UniqueConstraint("source", "source_ref"),
        Index(
            "ix_tenders_listing_embedding_hnsw",
            "listing_embedding",
            postgresql_using="hnsw",
            postgresql_ops={"listing_embedding": "vector_cosine_ops"},
        ),
    )

    source: Mapped[TenderSource] = mapped_column(str_enum(TenderSource, "tender_source"))
    source_ref: Mapped[str] = mapped_column(String(128))  # portal's bid/tender id
    source_url: Mapped[str | None] = mapped_column(String(1024))
    title: Mapped[str] = mapped_column(Text)
    organization: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str | None] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255))
    value_estimate: Mapped[Decimal | None] = mapped_column(Money)
    emd_amount: Mapped[Decimal | None] = mapped_column(Money)
    published_at: Mapped[datetime | None]
    bid_deadline: Mapped[datetime | None] = mapped_column(index=True)
    status: Mapped[TenderStatus] = mapped_column(
        str_enum(TenderStatus, "tender_status"),
        default=TenderStatus.OPEN,
        server_default=TenderStatus.OPEN.value,
    )
    # Portal-specific fields we don't model yet; keeps fetchers lossless.
    raw_meta: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    # Who can see it. NULL: a public notice fetched from a portal, shared by
    # every account. Set: a PDF a company uploaded, private to that company
    # (it may hold anything, and it is theirs). Deleting the company deletes it.
    owner_company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    # Embedding of the listing itself (title, buyer, category, location).
    # Most fetched tenders have no parsed PDF yet, so matching can't rely on
    # chunk embeddings alone. Filled by ingestion/listing.py.
    listing_embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))

    documents: Mapped[list["TenderDocument"]] = relationship(
        back_populates="tender", cascade="all, delete-orphan"
    )
    matches: Mapped[list["Match"]] = relationship(back_populates="tender")
    analyses: Mapped[list["Analysis"]] = relationship(back_populates="tender")


class TenderDocument(IdMixin, TimestampMixin, Base):
    __tablename__ = "tender_documents"
    # sha256 unique per tender: the same PDF re-uploaded or re-fetched is skipped.
    __table_args__ = (UniqueConstraint("tender_id", "sha256"),)

    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[TenderDocKind] = mapped_column(
        str_enum(TenderDocKind, "tender_doc_kind"),
        default=TenderDocKind.MAIN,
        server_default=TenderDocKind.MAIN.value,
    )
    filename: Mapped[str] = mapped_column(String(500))
    file_key: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int | None]
    parse_status: Mapped[ParseStatus] = mapped_column(
        str_enum(ParseStatus, "parse_status"),
        default=ParseStatus.PENDING,
        server_default=ParseStatus.PENDING.value,
    )
    parse_error: Mapped[str | None] = mapped_column(Text)
    # How many pages had no text layer and went through OCR; a high ratio is a
    # signal to treat extracted numbers with more suspicion.
    ocr_page_count: Mapped[int | None]
    # NULL: fetched from a portal. Set: uploaded by this company (the daily
    # upload limit counts these; only they may delete it or skip the check).
    uploaded_by_company_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), index=True
    )
    # The uploader said "analyse anyway" after the tender check rejected it.
    skip_tender_check: Mapped[bool] = mapped_column(default=False, server_default="false")

    tender: Mapped[Tender] = relationship(back_populates="documents")
    chunks: Mapped[list["TenderChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class TenderChunk(IdMixin, Base):
    __tablename__ = "tender_chunks"
    __table_args__ = (
        UniqueConstraint("tender_document_id", "chunk_index"),
        CheckConstraint("page_start >= 1 AND page_end >= page_start", name="page_range"),
        # HNSW over cosine distance: better recall/latency than IVFFlat and needs
        # no training step, so it works on an empty table from day one.
        Index(
            "ix_tender_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    tender_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tender_documents.id", ondelete="CASCADE"), index=True
    )
    # Denormalised so retrieval ("chunks for tender X") is one indexed filter
    # without a join; every citation needs the tender anyway.
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int]
    # Pages are 1-based, matching what a human sees in a PDF viewer, because
    # these numbers end up in citations.
    page_start: Mapped[int]
    page_end: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int | None]
    is_ocr: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Tables are stored as their own Markdown chunks so a criteria table is
    # never cut in half; the kind lets retrieval boost or filter them.
    kind: Mapped[ChunkKind] = mapped_column(
        str_enum(ChunkKind, "chunk_kind"),
        default=ChunkKind.TEXT,
        server_default=ChunkKind.TEXT.value,
    )
    # Which model produced `embedding`, so a model switch can re-embed only stale rows.
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))

    document: Mapped[TenderDocument] = relationship(back_populates="chunks")
