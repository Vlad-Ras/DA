"""Order persistence owned by the da_core schema."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    Table,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.models import metadata

workflow_field_definitions = Table(
    "workflow_field_definitions",
    metadata,
    Column(
        "workflow_id",
        UUID(as_uuid=True),
        ForeignKey("da_core.workflow_templates.id"),
        primary_key=True,
    ),
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("position", BigInteger, nullable=False),
    Column("definition", JSONB, nullable=False),
    CheckConstraint("position >= 0", name="workflow_field_position"),
    CheckConstraint(
        "coalesce(definition->>'id' = id::text, false)", name="workflow_field_definition_id"
    ),
)

number_policy = Table(
    "order_number_policy",
    metadata,
    Column("singleton", SmallInteger, primary_key=True),
    Column("policy", JSONB, nullable=False),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    CheckConstraint("singleton = 1", name="order_number_policy_singleton"),
    CheckConstraint("revision >= 1", name="order_number_policy_revision"),
)
number_policy_history = Table(
    "order_number_policy_history",
    metadata,
    Column("revision", BigInteger, primary_key=True),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("key_hash", String(64), nullable=False),
    Column("request_hash", String(64), nullable=False),
    UniqueConstraint("actor_id", "key_hash", name="order_number_policy_idempotency"),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("before", JSONB, nullable=False),
    Column("after", JSONB, nullable=False),
)
number_sequences = Table(
    "order_number_sequences",
    metadata,
    Column("period", String(16), primary_key=True),
    Column("counter", BigInteger, nullable=False),
    CheckConstraint("counter >= 1", name="order_number_counter_positive"),
)
number_registry = Table(
    "order_number_registry",
    metadata,
    Column("number", String(128), primary_key=True),
    Column("order_id", UUID(as_uuid=True), nullable=False, unique=True),
    UniqueConstraint("number", "order_id", name="order_number_identity"),
    Column("allocated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
orders = Table(
    "orders",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "number",
        String(128),
        nullable=False,
        unique=True,
    ),
    Column("title", String(256), nullable=False),
    Column("description", String(10000), nullable=False, server_default=""),
    Column("source", String(128), nullable=False, server_default=""),
    Column("state", String(24), nullable=False, server_default="draft"),
    Column("workflow_id", UUID(as_uuid=True), nullable=True),
    Column("workflow_version_id", UUID(as_uuid=True), nullable=True),
    Column("blocked_at", DateTime(timezone=True), nullable=True),
    Column("created_by", UUID(as_uuid=True), nullable=False, index=True),
    Column("deadline_at", DateTime(timezone=True), nullable=True),
    Column("deadline_date", Date, nullable=True),
    Column("archived_at", DateTime(timezone=True), nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["number", "id"],
        ["da_core.order_number_registry.number", "da_core.order_number_registry.order_id"],
        name="order_number_identity_fk",
    ),
    CheckConstraint("length(btrim(title)) > 0", name="order_title_nonempty"),
    CheckConstraint("revision >= 1", name="order_revision_positive"),
    CheckConstraint(
        "state IN ('draft','active','paused','completed','delivered','cancelled')",
        name="order_state_valid",
    ),
    ForeignKeyConstraint(
        ["workflow_id", "workflow_version_id"],
        ["da_core.workflow_versions.workflow_id", "da_core.workflow_versions.id"],
        name="order_version_fk",
    ),
    CheckConstraint(
        "(workflow_id IS NULL) = (workflow_version_id IS NULL)", name="order_version_pair"
    ),
    CheckConstraint("deadline_at IS NULL OR deadline_date IS NULL", name="order_deadline_one_kind"),
)
participants = Table(
    "order_participants",
    metadata,
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("kind", String(16), nullable=False),
    CheckConstraint("kind IN ('employee','client','partner')", name="order_participant_kind"),
    Index("order_participants_user_idx", "user_id", "kind", "order_id"),
    Index(
        "order_primary_client_unique",
        "order_id",
        unique=True,
        postgresql_where=Column("kind") == "client",
    ),
)
order_fields = Table(
    "order_fields",
    metadata,
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("position", BigInteger, nullable=False),
    Column("definition", JSONB, nullable=False),
    Column("value", JSONB(none_as_null=True), nullable=True),
    CheckConstraint("position >= 0", name="order_field_position"),
    CheckConstraint(
        "coalesce(definition->>'id' = id::text, false)", name="order_field_definition_id"
    ),
)
order_history = Table(
    "order_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False, index=True
    ),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("action", String(128), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("before", JSONB(none_as_null=True), nullable=True),
    Column("after", JSONB, nullable=False),
)
