"""Append-only log of every agent tool call."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Identity, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base


class AuditLog(Base):
    __tablename__ = "audit_log"

    # BIGINT identity instead of UUID: append-only, high-volume, and ordering by
    # id gives insertion order cheaply.
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)

    # SET NULL, not CASCADE: audit history must survive deleting an analysis.
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analyses.id", ondelete="SET NULL"), index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(128), index=True)  # graph run / trace id
    node: Mapped[str | None] = mapped_column(String(128))  # graph node that made the call
    tool: Mapped[str] = mapped_column(String(128))
    input: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    # A summary, not the full output: tool outputs can be whole chunk lists.
    output_summary: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None]
    model_name: Mapped[str | None] = mapped_column(String(128))
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    error: Mapped[str | None] = mapped_column(Text)
