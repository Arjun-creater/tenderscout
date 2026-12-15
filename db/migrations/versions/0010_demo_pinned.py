"""Demo mode: analyses kept as finished examples for every demo visitor.

Revision ID: 6c1d9e4a7b20
Revises: 3f82d5065e1c
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6c1d9e4a7b20"
down_revision: str | None = "3f82d5065e1c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analyses", sa.Column("pinned", sa.Boolean(), server_default="false", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("analyses", "pinned")
