"""SQL mappings of the order-specific production snapshot."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.models import metadata

order_stages = Table(
    "order_stages",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
    Column("template_stage_id", UUID(as_uuid=True), nullable=True),
    Column("name", String(128), nullable=False),
    Column("external_status", String(128), nullable=False),
    Column("position", BigInteger, nullable=False),
    Column("required", Boolean, nullable=False),
    Column("readiness", JSONB, nullable=False),
    Column("approval_mode", String(16), nullable=True),
    Column("state", String(24), nullable=False),
    Column("assignee_id", UUID(as_uuid=True), nullable=True),
    Column("accepted", Boolean, nullable=False, server_default="false"),
    Column("deadline_at", DateTime(timezone=True), nullable=True),
    Column("deadline_date", Date, nullable=True),
    Column("needs_review", Boolean, nullable=False, server_default="false"),
    Column("retired_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("order_id", "id", name="order_stage_identity"),
    CheckConstraint("position >= 0", name="order_stage_position"),
    CheckConstraint(
        "state IN ('pending','ready','in_progress','completed','skipped')", name="order_stage_state"
    ),
    CheckConstraint("NOT accepted OR assignee_id IS NOT NULL", name="order_stage_acceptance"),
    CheckConstraint("state <> 'skipped' OR NOT required", name="order_stage_required"),
    CheckConstraint("deadline_at IS NULL OR deadline_date IS NULL", name="stage_deadline_one_kind"),
    Index(
        "order_stage_active_position",
        "order_id",
        "position",
        unique=True,
        postgresql_where=text("retired_at IS NULL"),
    ),
    Index(
        "order_stage_executor",
        "assignee_id",
        "order_id",
        postgresql_where=text("retired_at IS NULL"),
    ),
)
stage_dependencies = Table(
    "stage_dependencies",
    metadata,
    Column("order_id", UUID(as_uuid=True), primary_key=True),
    Column("stage_id", UUID(as_uuid=True), primary_key=True),
    Column("dependency_id", UUID(as_uuid=True), primary_key=True),
    ForeignKeyConstraint(
        ["order_id", "stage_id"],
        ["da_core.order_stages.order_id", "da_core.order_stages.id"],
        name="stage_dependency_target",
    ),
    ForeignKeyConstraint(
        ["order_id", "dependency_id"],
        ["da_core.order_stages.order_id", "da_core.order_stages.id"],
        name="stage_dependency_source",
    ),
    CheckConstraint("stage_id <> dependency_id", name="stage_dependency_no_self"),
)
order_relations = Table(
    "order_relations",
    metadata,
    Column("source_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
    Column("target_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
    Column("reason", String(4000), nullable=False),
    CheckConstraint("source_id <> target_id", name="correction_not_self"),
    CheckConstraint("length(btrim(reason)) > 0", name="correction_reason"),
    UniqueConstraint("target_id", name="correction_one_source"),
)
