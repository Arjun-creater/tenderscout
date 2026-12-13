"""Private uploads, upload ownership, and the "not a tender" status (Phase 12c).

Existing tenders stay public (owner NULL): they were fetched or seeded.

Revision ID: 3f82d5065e1c
Revises: ed2137c75ae8
Create Date: 2026-12-13 06:20:17.453358
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "3f82d5065e1c"
down_revision: str | None = "ed2137c75ae8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Values are a CHECK constraint, not a native enum (db/base.py str_enum).
    op.drop_constraint(op.f("ck_tender_documents_parse_status"), "tender_documents", type_="check")
    op.create_check_constraint(
        op.f("ck_tender_documents_parse_status"),
        "tender_documents",
        "parse_status IN ('pending', 'processing', 'parsed', 'failed', 'rejected')",
    )
    op.add_column("tender_documents", sa.Column("uploaded_by_company_id", sa.UUID(), nullable=True))
    op.add_column(
        "tender_documents",
        sa.Column("skip_tender_check", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_index(
        op.f("ix_tender_documents_uploaded_by_company_id"),
        "tender_documents",
        ["uploaded_by_company_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_tender_documents_uploaded_by_company_id_companies"),
        "tender_documents",
        "companies",
        ["uploaded_by_company_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("tenders", sa.Column("owner_company_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_tenders_owner_company_id"), "tenders", ["owner_company_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_tenders_owner_company_id_companies"),
        "tenders",
        "companies",
        ["owner_company_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE tender_documents SET parse_status = 'failed' WHERE parse_status = 'rejected'"
    )
    op.drop_constraint(op.f("ck_tender_documents_parse_status"), "tender_documents", type_="check")
    op.create_check_constraint(
        op.f("ck_tender_documents_parse_status"),
        "tender_documents",
        "parse_status IN ('pending', 'processing', 'parsed', 'failed')",
    )
    op.drop_constraint(op.f("fk_tenders_owner_company_id_companies"), "tenders", type_="foreignkey")
    op.drop_index(op.f("ix_tenders_owner_company_id"), table_name="tenders")
    op.drop_column("tenders", "owner_company_id")
    op.drop_constraint(
        op.f("fk_tender_documents_uploaded_by_company_id_companies"),
        "tender_documents",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_tender_documents_uploaded_by_company_id"), table_name="tender_documents")
    op.drop_column("tender_documents", "skip_tender_check")
    op.drop_column("tender_documents", "uploaded_by_company_id")
