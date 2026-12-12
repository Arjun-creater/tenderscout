"""analysis assessment: score, reasons, missing documents

Revision ID: bcfa95c45bff
Revises: e4c2af7bb210
Create Date: 2026-12-11 13:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "bcfa95c45bff"
down_revision: str | None = "e4c2af7bb210"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("analyses", sa.Column("score", sa.Float(), nullable=True))
    op.add_column(
        "analyses",
        sa.Column(
            "reasons", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )
    op.add_column(
        "analyses",
        sa.Column(
            "missing_documents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_analyses_score_range"), "analyses", "score IS NULL OR (score >= 0 AND score <= 100)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_analyses_score_range"), "analyses", type_="check")
    op.drop_column("analyses", "missing_documents")
    op.drop_column("analyses", "reasons")
    op.drop_column("analyses", "score")
