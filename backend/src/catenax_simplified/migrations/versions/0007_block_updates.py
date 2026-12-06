"""block notification updates: partners' feedback agreement, PART_BLOCKED kept local

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("partners") as batch:
        batch.add_column(
            sa.Column(
                "block_feedback_agreed", sa.Boolean(), server_default=sa.false(), nullable=False
            )
        )
    with op.batch_alter_table("block_parts") as batch:
        batch.add_column(
            sa.Column("local_only", sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("block_parts") as batch:
        batch.drop_column("local_only")
    with op.batch_alter_table("partners") as batch:
        batch.drop_column("block_feedback_agreed")
