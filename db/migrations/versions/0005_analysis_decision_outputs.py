"""analysis decision outputs: Q&A, checklist, drafts, decision note

Revision ID: 7d2e4b19c0a6
Revises: bcfa95c45bff
Create Date: 2026-12-11 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7d2e4b19c0a6"
down_revision: str | None = "bcfa95c45bff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_LISTS = ("qa", "checklist", "drafts")


def upgrade() -> None:
    for name in JSON_LISTS:
        op.add_column(
            "analyses",
            sa.Column(
                name, postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
            ),
        )
    op.add_column("analyses", sa.Column("decision_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("analyses", "decision_note")
    for name in reversed(JSON_LISTS):
        op.drop_column("analyses", name)
