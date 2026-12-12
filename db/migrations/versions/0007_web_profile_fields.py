"""Fields the web app shows: greeting name, year founded, matching value range, document issuer.

Revision ID: 1307c49fc58f
Revises: f9b35022057a
Create Date: 2026-12-12 14:43:34.319322
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "1307c49fc58f"
down_revision: str | None = "f9b35022057a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("contact_name", sa.String(length=255), nullable=True))
    op.add_column("companies", sa.Column("founded_year", sa.Integer(), nullable=True))
    op.add_column(
        "companies", sa.Column("min_tender_value", sa.Numeric(precision=18, scale=2), nullable=True)
    )
    op.add_column(
        "companies", sa.Column("max_tender_value", sa.Numeric(precision=18, scale=2), nullable=True)
    )
    op.add_column("company_documents", sa.Column("issued_by", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("company_documents", "issued_by")
    op.drop_column("companies", "max_tender_value")
    op.drop_column("companies", "min_tender_value")
    op.drop_column("companies", "founded_year")
    op.drop_column("companies", "contact_name")
