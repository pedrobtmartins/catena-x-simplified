"""Database tables (SQLAlchemy). The schema is created and migrated by Alembic
(``storage/migrations``); a change here needs a migration.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base of every table."""

    pass


class PartRow(Base):
    """A part read from a SerialPart, Batch or JustInSequencePart aspect: an own part, or a
    direct partner's part cached by the partner sync. Keyed by its Catena-X ID
    (``globalAssetId``). ``kind``: serial, batch or jis (``aspects.PartKind``).
    """

    __tablename__ = "parts"

    global_asset_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    semantic_id: Mapped[str] = mapped_column(String(255))
    manufacturer_id: Mapped[str | None] = mapped_column(String(32), index=True)
    is_own: Mapped[bool] = mapped_column(Boolean, index=True)
    manufacturer_part_id: Mapped[str | None] = mapped_column(String(255), index=True)
    customer_part_id: Mapped[str | None] = mapped_column(String(255))
    name_at_manufacturer: Mapped[str | None] = mapped_column(String(255))
    name_at_customer: Mapped[str | None] = mapped_column(String(255))
    local_identifiers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    production_date: Mapped[str | None] = mapped_column(String(64))
    country: Mapped[str | None] = mapped_column(String(8))
    site_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    classifications: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RelationRow(Base):
    """One link of a one-level as-built tree, as declared by an aspect.

    ``source`` is ``bom`` (SingleLevelBomAsBuilt: the parent contains the child) or
    ``usage`` (SingleLevelUsageAsBuilt: the child went into the parent). ``declared_by`` is
    the twin whose aspect declared it, so a re-sync replaces exactly its own links.
    ``business_partner`` is the BPNL of the counterpart: the child's maker for a BoM link,
    the parent's owner for a usage link. The counterpart may not be cached.
    """

    __tablename__ = "relations"
    __table_args__ = (
        UniqueConstraint("parent_id", "child_id", "source", name="uq_relation"),
        Index("ix_relations_declared", "declared_by", "source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    parent_id: Mapped[str] = mapped_column(String(255), index=True)
    child_id: Mapped[str] = mapped_column(String(255), index=True)
    source: Mapped[str] = mapped_column(String(16))
    declared_by: Mapped[str] = mapped_column(String(255))
    business_partner: Mapped[str | None] = mapped_column(String(32))
    quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(64))
    is_only_potential_parent: Mapped[bool] = mapped_column(Boolean, default=False)


class SyncRunRow(Base):
    """One own-twin sync run and what it reported."""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    twins: Mapped[int] = mapped_column(default=0)
    parts: Mapped[int] = mapped_column(default=0)
    relation_sets: Mapped[int] = mapped_column(default=0)
    unsupported_submodels: Mapped[int] = mapped_column(default=0)
    removed_parts: Mapped[int] = mapped_column(default=0)
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class PartnerRow(Base):
    """A direct partner: how to reach its connector and how its last sync went."""

    __tablename__ = "partners"

    bpnl: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255))
    connector_address: Mapped[str | None] = mapped_column(String(512))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ok | partial | failed | no_connector
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_message: Mapped[str | None] = mapped_column(String(2000))
    twins_found: Mapped[int] = mapped_column(default=0)
    twins_missing: Mapped[int] = mapped_column(default=0)
    # Partner syncs that failed in a row; the periodic sync tries such a partner less often.
    consecutive_failures: Mapped[int] = mapped_column(default=0, server_default="0")
    # The partner agreed to be told when we blocked parts it asked us to block (PART_BLOCKED).
    # The KIT requires this agreement before such feedback is sent; off until set.
    block_feedback_agreed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sql_text("false")
    )


class PartnerSyncRunRow(Base):
    """One partner sync run: totals, and per partner how it went (``partners``: the progress
    rows at the end of the run)."""

    __tablename__ = "partner_sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    elapsed_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    # manual | periodic | selection
    trigger: Mapped[str] = mapped_column(String(16))
    full: Mapped[bool] = mapped_column(Boolean, default=True)
    partners_total: Mapped[int] = mapped_column(default=0)
    linked_twins: Mapped[int] = mapped_column(default=0)
    twins_cached: Mapped[int] = mapped_column(default=0)
    twins_fresh: Mapped[int] = mapped_column(default=0)
    twins_missing: Mapped[int] = mapped_column(default=0)
    twins_failed: Mapped[int] = mapped_column(default=0)
    removed_parts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(String(2000))
    partners: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class PartnerCheckRow(Base):
    """One connectivity check of a partner's connector and its steps."""

    __tablename__ = "partner_checks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    bpnl: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(16))  # discovery | catalog | full
    status: Mapped[str] = mapped_column(String(16))  # healthy | degraded | failed
    connector_address: Mapped[str | None] = mapped_column(String(512))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # [{key, name, status, detail}], in the order they ran.
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class NotificationRow(Base):
    """A quality alert or investigation exchanged with one direct partner."""

    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("partner_bpnl", "notification_id", name="uq_notification"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # The KIT's notificationId, shared with the partner.
    notification_id: Mapped[str] = mapped_column(String(64))
    # messageId of the message that created the notification on the receiver's side.
    initial_message_id: Mapped[str | None] = mapped_column(String(64), index=True)
    type: Mapped[str] = mapped_column(String(16))  # alert | investigation
    direction: Mapped[str] = mapped_column(String(16), index=True)  # outbound | inbound
    partner_bpnl: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    severity: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(String(1000))
    affected_items: Mapped[list[str]] = mapped_column(JSON, default=list)
    expected_response_by: Mapped[str | None] = mapped_column(String(64))
    related_message_id: Mapped[str | None] = mapped_column(String(64))
    # Local link to the notification this one was forwarded from (the previous hop).
    forwarded_from_id: Mapped[int | None] = mapped_column(index=True)
    # Notification API version used on the wire, when known.
    api_version: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NotificationMessageRow(Base):
    """Every message sent or received for a notification, as exchanged."""

    __tablename__ = "notification_messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    notification_pk: Mapped[int] = mapped_column(index=True)
    direction: Mapped[str] = mapped_column(String(16))  # outbound | inbound
    operation: Mapped[str] = mapped_column(String(16))  # receive | update
    message_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str | None] = mapped_column(String(16))
    information: Mapped[str | None] = mapped_column(String(1000))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class BlockNotificationRow(Base):
    """A block notification exchanged with one direct partner: the first message (``receive``)
    with its parts. The API has no notification ID; the first message's ``messageId`` stands for
    the notification, and updates find its parts by ``problem_id`` and Catena-X ID.
    """

    __tablename__ = "block_notifications"
    __table_args__ = (
        UniqueConstraint("direction", "partner_bpnl", "message_id", name="uq_block_notification"),
        Index("ix_block_notifications_problem", "partner_bpnl", "problem_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # messageId of the first message, which created the notification on both sides.
    message_id: Mapped[str] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(16), index=True)  # outbound | inbound
    partner_bpnl: Mapped[str] = mapped_column(String(32))
    # The customer's reference of the problem, exactly as entered; compared as is.
    problem_id: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), index=True)
    problem_description: Mapped[str | None] = mapped_column(String(1000))
    sent_at: Mapped[str | None] = mapped_column(String(64))
    expected_response_by: Mapped[str | None] = mapped_column(String(64))
    related_message_id: Mapped[str | None] = mapped_column(String(64))
    # Block Notification API version used on the wire.
    api_version: Mapped[str | None] = mapped_column(String(16))
    # Why the last delivery of a draft failed (sending only).
    last_error: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BlockPartRow(Base):
    """One part of a block notification and its block status. ``direction``, ``partner_bpnl``
    and ``problem_id`` repeat the notification's, so that at most one block per part, problem
    and partner is ACTIVE (a partial unique index).
    """

    __tablename__ = "block_parts"
    __table_args__ = (
        UniqueConstraint("notification_pk", "part_key", name="uq_block_part"),
        Index("ix_block_parts_lookup", "partner_bpnl", "problem_id", "part_key"),
        Index(
            "uq_block_parts_active",
            "direction",
            "partner_bpnl",
            "problem_id",
            "part_key",
            unique=True,
            sqlite_where=sql_text("block_status = 'ACTIVE'"),
            postgresql_where=sql_text("block_status = 'ACTIVE'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    notification_pk: Mapped[int] = mapped_column(index=True)
    direction: Mapped[str] = mapped_column(String(16))
    partner_bpnl: Mapped[str] = mapped_column(String(32))
    problem_id: Mapped[str] = mapped_column(String(255))
    # The Catena-X ID as the partner wrote it, and as compared (urn:uuid:, lower case).
    catenax_id: Mapped[str] = mapped_column(String(255))
    part_key: Mapped[str] = mapped_column(String(255))
    block_status: Mapped[str] = mapped_column(String(16))
    # The part's entry of blockInformations as sent or received (all its block information).
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Sending only: where each value came from (our data, or the user for all parts or for this
    # part), by field name.
    sources: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # We set PART_BLOCKED here without telling the partner (no feedback agreed): for the partner
    # the part is still ACTIVE, and its updates are judged so.
    local_only: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sql_text("false")
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BlockMessageRow(Base):
    """Every block notification message sent or received, as exchanged: one row per notification
    it concerns (an update may change parts of several notifications about one problem).
    """

    __tablename__ = "block_messages"
    __table_args__ = (Index("ix_block_messages_message", "partner_bpnl", "message_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    notification_pk: Mapped[int] = mapped_column(index=True)
    direction: Mapped[str] = mapped_column(String(16))  # outbound | inbound
    operation: Mapped[str] = mapped_column(String(16))  # receive | update
    partner_bpnl: Mapped[str] = mapped_column(String(32))
    message_id: Mapped[str] = mapped_column(String(64))
    notification_status: Mapped[str | None] = mapped_column(String(16))
    # problemDescription of a receive, updateReason of an update.
    text: Mapped[str | None] = mapped_column(String(1000))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ConfigValueRow(Base):
    """A setting entered in the UI by an admin. Settings from the deployment win over these;
    secret values are encrypted with a key derived from CXS_SECRET_KEY."""

    __tablename__ = "config_values"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    secret: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str] = mapped_column(String(64))
