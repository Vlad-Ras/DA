"""A-owned private preferences, recipient snapshots and notification read state."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Table,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.models import metadata

notification_targets = Table(
    "notification_targets",
    metadata,
    Column(
        "event_id",
        UUID(as_uuid=True),
        ForeignKey("da_core.notification_outbox.event_id"),
        primary_key=True,
    ),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
)
notification_inbox = Table(
    "notification_inbox",
    metadata,
    Column("event_id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("delivered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("read_at", DateTime(timezone=True), nullable=True),
    ForeignKeyConstraint(
        ["event_id", "user_id"],
        ["da_core.notification_targets.event_id", "da_core.notification_targets.user_id"],
    ),
    Index("notification_recipient_idx", "user_id", "event_id"),
)
user_preferences = Table(
    "user_preferences",
    metadata,
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("revision", BigInteger, nullable=False),
    Column("data", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("revision >= 1", name="preferences_revision"),
)
