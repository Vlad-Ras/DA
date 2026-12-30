from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.db import SCHEMA

metadata = MetaData(schema=SCHEMA)
workflows = Table(
    "workflow_templates",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("archived", Boolean, nullable=False, server_default="false"),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(name)) > 0", name="workflow_name_nonempty"),
    CheckConstraint("revision >= 1", name="workflow_revision_positive"),
)
stages = Table(
    "workflow_draft_stages",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workflow_id",
        UUID(as_uuid=True),
        ForeignKey("da_core.workflow_templates.id"),
        nullable=False,
    ),
    Column("name", String(128), nullable=False),
    Column("external_status", String(128), nullable=False),
    Column("position", BigInteger, nullable=False),
    Column("required", Boolean, nullable=False, server_default="true"),
    Column("dependencies", JSONB, nullable=True),
    Column("readiness", JSONB, nullable=False, server_default='["manual"]'),
    Column("approval_mode", String(16), nullable=True),
    UniqueConstraint("workflow_id", "position", name="workflow_stage_position_unique"),
    CheckConstraint("position >= 0", name="stage_position_nonnegative"),
    CheckConstraint("length(btrim(name)) > 0", name="stage_name_nonempty"),
    CheckConstraint("length(btrim(external_status)) > 0", name="stage_status_nonempty"),
)
history = Table(
    "workflow_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workflow_id",
        UUID(as_uuid=True),
        ForeignKey("da_core.workflow_templates.id"),
        nullable=False,
        index=True,
    ),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("action", String(128), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("snapshot", JSONB, nullable=False),
)
outbox = Table(
    "outbox_events",
    metadata,
    Column("event_id", UUID(as_uuid=True), primary_key=True),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("object_type", String(64), nullable=False),
    Column("object_id", UUID(as_uuid=True), nullable=False),
    Column("action", String(128), nullable=False),
    Column("result", String(16), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("delivered_at", DateTime(timezone=True), nullable=True),
    Column("last_error", String(64), nullable=True),
    CheckConstraint("attempts >= 0", name="outbox_attempts_nonnegative"),
    CheckConstraint("result IN ('success', 'failure')", name="outbox_result_valid"),
)
idempotency = Table(
    "idempotency_keys",
    metadata,
    Column("actor_id", UUID(as_uuid=True), primary_key=True),
    Column("operation", String(128), primary_key=True),
    Column("key_hash", String(64), primary_key=True),
    Column("request_hash", String(64), nullable=False),
    Column(
        "object_id", UUID(as_uuid=True), ForeignKey("da_core.workflow_templates.id"), nullable=True
    ),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=True),
    Column("inquiry_id", UUID(as_uuid=True), ForeignKey("da_core.inquiries.id"), nullable=True),
    Column("response", JSONB, nullable=False),
    Column("etag", String(256), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


versions = Table(
    "workflow_versions",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "workflow_id",
        UUID(as_uuid=True),
        ForeignKey("da_core.workflow_templates.id"),
        nullable=False,
    ),
    Column("version", BigInteger, nullable=False),
    Column("draft_revision", BigInteger, nullable=False),
    Column("snapshot", JSONB, nullable=False),
    UniqueConstraint("workflow_id", "version", name="workflow_version_unique"),
    UniqueConstraint("workflow_id", "id", name="workflow_version_identity"),
    CheckConstraint("version >= 1 AND draft_revision >= 1", name="workflow_version_positive"),
    CheckConstraint(
        "coalesce(snapshot->>'id' = id::text AND "
        "snapshot->>'workflow_id' = workflow_id::text AND "
        "snapshot->>'version' = version::text AND "
        "snapshot->>'draft_revision' = draft_revision::text, false)",
        name="workflow_version_snapshot_identity",
    ),
)
