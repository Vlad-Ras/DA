"""Independent client inquiries and their immutable business history."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID

from da_core.models import metadata

inquiries = Table(
    "inquiries",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("customer_id", UUID(as_uuid=True), nullable=False),
    Column("assignee_id", UUID(as_uuid=True), nullable=True),
    Column("title", String(256), nullable=False),
    Column("text", String(10000), nullable=False),
    Column("state", String(24), nullable=False),
    Column("linked_order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=True),
    Column("revision", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(
        "state IN ('new','accepted','awaiting_customer','rejected','linked')", name="inquiry_state"
    ),
    CheckConstraint("(state='linked')=(linked_order_id IS NOT NULL)", name="inquiry_link_state"),
    CheckConstraint("(state='new')=(assignee_id IS NULL)", name="inquiry_owner_state"),
    CheckConstraint("revision>=1", name="inquiry_revision"),
    CheckConstraint("length(btrim(title))>0 AND length(btrim(text))>0", name="inquiry_nonempty"),
    Index("inquiry_customer_idx", "customer_id", "created_at", "id"),
    Index("inquiry_triage_idx", "assignee_id", "state", "created_at", "id"),
    Index("inquiry_order_idx", "linked_order_id"),
)
inquiry_history = Table(
    "inquiry_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("inquiry_id", UUID(as_uuid=True), ForeignKey("da_core.inquiries.id"), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("actor_kind", String(16), nullable=False),
    Column("action", String(16), nullable=False),
    Column("text", String(10000), nullable=True),
    Column("before_state", String(24), nullable=True),
    Column("after_state", String(24), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    UniqueConstraint("inquiry_id", "revision", name="inquiry_history_revision"),
)
