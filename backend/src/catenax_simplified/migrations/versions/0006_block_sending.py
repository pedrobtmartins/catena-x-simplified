"""block notifications: delivery errors of drafts, sources of the values sent

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("block_notifications") as batch:
        batch.add_column(sa.Column("last_error", sa.String(length=2000), nullable=True))
    with op.batch_alter_table("block_parts") as batch:
        batch.add_column(sa.Column("sources", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("block_parts") as batch:
        batch.drop_column("sources")
    with op.batch_alter_table("block_notifications") as batch:
        batch.drop_column("last_error")
