"""block notifications, their parts and messages

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = sa.text("block_status = 'ACTIVE'")


def upgrade() -> None:
    op.create_table(
        "block_notifications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("partner_bpnl", sa.String(length=32), nullable=False),
        sa.Column("problem_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("problem_description", sa.String(length=1000), nullable=True),
        sa.Column("sent_at", sa.String(length=64), nullable=True),
        sa.Column("expected_response_by", sa.String(length=64), nullable=True),
        sa.Column("related_message_id", sa.String(length=64), nullable=True),
        sa.Column("api_version", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "direction", "partner_bpnl", "message_id", name="uq_block_notification"
        ),
    )
    op.create_index(
        "ix_block_notifications_problem",
        "block_notifications",
        ["partner_bpnl", "problem_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_block_notifications_direction"),
        "block_notifications",
        ["direction"],
        unique=False,
    )
    op.create_index(
        op.f("ix_block_notifications_status"), "block_notifications", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_block_notifications_created_at"),
        "block_notifications",
        ["created_at"],
        unique=False,
    )

    op.create_table(
        "block_parts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("notification_pk", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("partner_bpnl", sa.String(length=32), nullable=False),
        sa.Column("problem_id", sa.String(length=255), nullable=False),
        sa.Column("catenax_id", sa.String(length=255), nullable=False),
        sa.Column("part_key", sa.String(length=255), nullable=False),
        sa.Column("block_status", sa.String(length=16), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notification_pk", "part_key", name="uq_block_part"),
    )
    op.create_index(
        op.f("ix_block_parts_notification_pk"), "block_parts", ["notification_pk"], unique=False
    )
    op.create_index(
        "ix_block_parts_lookup",
        "block_parts",
        ["partner_bpnl", "problem_id", "part_key"],
        unique=False,
    )
    # At most one ACTIVE block per part, problem, partner and direction.
    op.create_index(
        "uq_block_parts_active",
        "block_parts",
        ["direction", "partner_bpnl", "problem_id", "part_key"],
        unique=True,
        sqlite_where=ACTIVE,
        postgresql_where=ACTIVE,
    )

    op.create_table(
        "block_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("notification_pk", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column("partner_bpnl", sa.String(length=32), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("notification_status", sa.String(length=16), nullable=True),
        sa.Column("text", sa.String(length=1000), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_block_messages_notification_pk"),
        "block_messages",
        ["notification_pk"],
        unique=False,
    )
    op.create_index(
        "ix_block_messages_message", "block_messages", ["partner_bpnl", "message_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_block_messages_message", table_name="block_messages")
    op.drop_index(op.f("ix_block_messages_notification_pk"), table_name="block_messages")
    op.drop_table("block_messages")
    op.drop_index("uq_block_parts_active", table_name="block_parts")
    op.drop_index("ix_block_parts_lookup", table_name="block_parts")
    op.drop_index(op.f("ix_block_parts_notification_pk"), table_name="block_parts")
    op.drop_table("block_parts")
    op.drop_index(op.f("ix_block_notifications_created_at"), table_name="block_notifications")
    op.drop_index(op.f("ix_block_notifications_status"), table_name="block_notifications")
    op.drop_index(op.f("ix_block_notifications_direction"), table_name="block_notifications")
    op.drop_index("ix_block_notifications_problem", table_name="block_notifications")
    op.drop_table("block_notifications")
