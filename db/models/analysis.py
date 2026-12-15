"""Agent outputs: matches (matching graph) and analyses (bid-analysis graph)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, IdMixin, TimestampMixin, str_enum
from db.models.enums import AnalysisStatus, HumanDecision, Recommendation

if TYPE_CHECKING:
    from db.models.company import Company
    from db.models.tender import Tender


class Match(IdMixin, TimestampMixin, Base):
    """One row per (company, tender) the matching graph considered.

    Scores from each funnel stage are kept separately so we can evaluate where
    good tenders get dropped (SQL filter vs embedding vs LLM rerank).
    """

    __tablename__ = "matches"
    __table_args__ = (UniqueConstraint("company_id", "tender_id"),)

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), index=True
    )
    embedding_score: Mapped[float | None]
    llm_score: Mapped[float | None]
    llm_reason: Mapped[str | None] = mapped_column(Text)
    model_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    notified_at: Mapped[datetime | None]
    # Things the reranker thinks could block eligibility ("needs ISO 27001").
    concerns: Mapped[list[str]] = mapped_column(default=list, server_default="[]")
    # The run that last scored this pair (SET NULL: runs can be pruned).
    match_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("match_runs.id", ondelete="SET NULL"), index=True
    )

    company: Mapped["Company"] = relationship(back_populates="matches")
    tender: Mapped["Tender"] = relationship(back_populates="matches")


class MatchRun(IdMixin, TimestampMixin, Base):
    """One matching run for one company: the funnel counts and what it cost.

    The point of this table is the cheap-filters-first argument, measured:
    how many tenders each stage removed before any LLM token was spent, the
    tokens and cost actually spent, and an estimate of what sending every
    open tender to the LLM would have cost (agents/match_cost.py).
    """

    __tablename__ = "match_runs"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32))  # running | completed | partial | failed
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None]

    # The funnel: each stage's count is <= the previous one.
    open_tenders: Mapped[int] = mapped_column(default=0, server_default="0")
    after_filters: Mapped[int] = mapped_column(default=0, server_default="0")
    after_embedding: Mapped[int] = mapped_column(default=0, server_default="0")
    reranked: Mapped[int] = mapped_column(default=0, server_default="0")
    matched: Mapped[int] = mapped_column(default=0, server_default="0")  # llm_score >= threshold

    model_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    llm_calls: Mapped[int] = mapped_column(default=0, server_default="0")
    tokens_in: Mapped[int] = mapped_column(default=0, server_default="0")
    tokens_out: Mapped[int] = mapped_column(default=0, server_default="0")
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))  # as billed; 0 on free tiers
    # "No filters" baseline: every open tender sent to the same rerank prompt.
    baseline_tokens_in: Mapped[int] = mapped_column(default=0, server_default="0")
    baseline_tokens_out: Mapped[int] = mapped_column(default=0, server_default="0")
    # Both priced at one reference model's list price, so savings are shown
    # in dollars even when the run itself used a free tier.
    reference_model: Mapped[str | None] = mapped_column(String(128))
    reference_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    baseline_reference_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    error: Mapped[str | None] = mapped_column(Text)


class Analysis(IdMixin, TimestampMixin, Base):
    """One bid-analysis run.

    requirements / check_results / risks are JSONB, not child tables: they are
    produced and read as a unit per analysis, and their shape will evolve with
    prompts. Pydantic models (agents/state.py) enforce source_page / source_quote on
    every requirement and status + evidence on every check result.
    """

    __tablename__ = "analyses"
    __table_args__ = (
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="score_range"),
    )

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[AnalysisStatus] = mapped_column(
        str_enum(AnalysisStatus, "analysis_status"),
        default=AnalysisStatus.PENDING,
        server_default=AnalysisStatus.PENDING.value,
    )
    # LangGraph checkpoint thread; lets us resume the graph after the human interrupt.
    thread_id: Mapped[str | None] = mapped_column(String(128), unique=True)

    # Reproducibility: which model + prompt produced this output.
    model_name: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str] = mapped_column(String(64))

    requirements: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")
    check_results: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")
    risks: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")
    recommendation: Mapped[Recommendation | None] = mapped_column(
        str_enum(Recommendation, "recommendation")
    )
    summary: Mapped[str | None] = mapped_column(Text)
    # Aggregator output (agents/scoring.py): 0-100, the reasons behind the
    # recommendation, and the documents the company must arrange.
    score: Mapped[float | None]
    reasons: Mapped[list[str]] = mapped_column(default=list, server_default="[]")
    missing_documents: Mapped[list[dict[str, Any]]] = mapped_column(
        default=list, server_default="[]"
    )
    error: Mapped[str | None] = mapped_column(Text)

    # After the human decision: Q&A asked while deciding, and (on bid) the
    # compliance checklist and document drafts. Same JSONB reasoning as above.
    qa: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")
    checklist: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")
    drafts: Mapped[list[dict[str, Any]]] = mapped_column(default=list, server_default="[]")

    # Human-in-the-loop: the final call is always a person's.
    decision: Mapped[HumanDecision | None] = mapped_column(
        str_enum(HumanDecision, "human_decision")
    )
    decided_by: Mapped[str | None] = mapped_column(String(255))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)

    # Demo mode: a finished example kept for every visitor of the shared demo
    # account. Not removed by the demo cleanup, and read-only there
    # (scripts/demo.py pins; apps/worker/tasks/demo.py cleans).
    pinned: Mapped[bool] = mapped_column(default=False, server_default="false")

    company: Mapped["Company"] = relationship(back_populates="analyses")
    tender: Mapped["Tender"] = relationship(back_populates="analyses")
