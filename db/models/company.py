"""Company side: the bidder's profile, documents and track record."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.config import EMBEDDING_DIM
from db.base import Base, IdMixin, TimestampMixin, str_enum
from db.models.enums import ClientType, CompanyDocType, FlagStatus, MsmeCategory

if TYPE_CHECKING:
    from db.models.analysis import Analysis, Match

# All money is INR, Numeric(18, 2): never float for amounts used in eligibility
# comparisons ("turnover >= 1.5 crore"), rounding errors would flip results.
Money = Numeric(18, 2)


class Company(IdMixin, TimestampMixin, Base):
    __tablename__ = "companies"

    name: Mapped[str] = mapped_column(String(255))
    # Who the web app greets until Phase 8 adds user accounts.
    contact_name: Mapped[str | None] = mapped_column(String(255))
    founded_year: Mapped[int | None]
    gstin: Mapped[str | None] = mapped_column(String(15), unique=True)
    pan: Mapped[str | None] = mapped_column(String(10))
    udyam_no: Mapped[str | None] = mapped_column(String(32))
    msme_category: Mapped[MsmeCategory | None] = mapped_column(
        str_enum(MsmeCategory, "msme_category")
    )
    state: Mapped[str | None] = mapped_column(String(64))
    # {"2023-24": "15000000.00", ...}: tenders ask for "average of last 3 FYs",
    # so keep per-year values instead of a single number.
    annual_turnover: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    net_worth: Mapped[Decimal | None] = mapped_column(Money)
    sectors: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list, server_default="{}")
    operating_states: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), default=list, server_default="{}"
    )
    keywords: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), default=list, server_default="{}"
    )
    # Matching preferences (INR). Null: no minimum, and the maximum defaults
    # to MATCH_MAX_VALUE_MULTIPLE x average turnover. Unpriced tenders always pass.
    min_tender_value: Mapped[Decimal | None] = mapped_column(Money)
    max_tender_value: Mapped[Decimal | None] = mapped_column(Money)
    # Embedding of a text summary of the profile; used by the matching graph.
    profile_embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # Where the daily digest of new matches goes (either may be empty).
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64))
    notify_email: Mapped[str | None] = mapped_column(String(320))

    documents: Mapped[list["CompanyDocument"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    past_projects: Mapped[list["PastProject"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    matches: Mapped[list["Match"]] = relationship(back_populates="company")
    analyses: Mapped[list["Analysis"]] = relationship(back_populates="company")


class CompanyDocument(IdMixin, TimestampMixin, Base):
    __tablename__ = "company_documents"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    doc_type: Mapped[CompanyDocType] = mapped_column(str_enum(CompanyDocType, "company_doc_type"))
    title: Mapped[str] = mapped_column(String(255))
    issued_by: Mapped[str | None] = mapped_column(String(255))
    file_key: Mapped[str] = mapped_column(String(512))  # MinIO object key
    issued_on: Mapped[date | None]
    # Expired certificates are a top reason for rejection; checkers compare
    # this against the tender's bid deadline, not "today".
    valid_until: Mapped[date | None]

    company: Mapped[Company] = relationship(back_populates="documents")


class PastProject(IdMixin, TimestampMixin, Base):
    __tablename__ = "past_projects"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(500))
    client_name: Mapped[str] = mapped_column(String(255))
    client_type: Mapped[ClientType] = mapped_column(str_enum(ClientType, "client_type"))
    value: Mapped[Decimal] = mapped_column(Money)
    start_date: Mapped[date | None]
    end_date: Mapped[date | None]
    description: Mapped[str | None] = mapped_column(Text)
    completion_cert_key: Mapped[str | None] = mapped_column(String(512))

    company: Mapped[Company] = relationship(back_populates="past_projects")


class DocumentFlag(IdMixin, TimestampMixin, Base):
    """A document the company needs but doesn't have (or has expired).

    Raised by agents through company-mcp's flag_missing_document, shown to the
    user later (UI / digest). At most one *open* flag per (company, tender,
    doc_type): the partial unique index makes the tool idempotent, so an agent
    re-running an analysis doesn't pile up duplicates.
    """

    __tablename__ = "document_flags"
    __table_args__ = (
        Index(
            "uq_document_flags_open",
            "company_id",
            "tender_id",
            "doc_type",
            unique=True,
            postgresql_where=text("status = 'open'"),
            # NULLS NOT DISTINCT (PG15+): company-wide flags (tender_id NULL) dedupe too.
            postgresql_nulls_not_distinct=True,
        ),
    )

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    tender_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE")
    )
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analyses.id", ondelete="SET NULL")
    )
    doc_type: Mapped[CompanyDocType] = mapped_column(str_enum(CompanyDocType, "flag_doc_type"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[FlagStatus] = mapped_column(
        str_enum(FlagStatus, "flag_status"),
        default=FlagStatus.OPEN,
        server_default=FlagStatus.OPEN.value,
    )
    resolved_at: Mapped[datetime | None]
