"""A-owned task identities, immutable partner history and exact version results."""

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
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.models import metadata

partner_tasks = Table(
    "partner_tasks",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
    Column("stage_id", UUID(as_uuid=True), nullable=True),
    Column("partner_id", UUID(as_uuid=True), nullable=False),
    Column("title", String(256), nullable=False),
    Column("instructions", String(10000), nullable=False),
    Column("requires_material", Boolean, nullable=False, server_default="true"),
    Column("state", String(16), nullable=False),
    Column("deadline_at", DateTime(timezone=True), nullable=True),
    Column("deadline_date", Date, nullable=True),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("created_by", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("order_id", "id", "partner_id", name="partner_task_scope_identity"),
    ForeignKeyConstraint(
        ["order_id", "stage_id"], ["da_core.order_stages.order_id", "da_core.order_stages.id"]
    ),
    CheckConstraint(
        "state IN ('assigned','accepted','declined','submitted','rework','completed','withdrawn')",
        name="partner_task_state",
    ),
    CheckConstraint("deadline_at IS NULL OR deadline_date IS NULL", name="partner_task_deadline"),
    CheckConstraint("revision>=1", name="partner_task_revision"),
    CheckConstraint("length(btrim(title))>0", name="partner_task_title"),
    Index("partner_task_order_idx", "order_id", "partner_id", "state"),
    Index("partner_task_recipient_idx", "partner_id", "state", "created_at", "id"),
)
partner_task_history = Table(
    "partner_task_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("da_core.partner_tasks.id"), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("action", String(64), nullable=False),
    Column("reason", String(4000), nullable=True),
    Column("before", JSONB(none_as_null=True), nullable=True),
    Column("after", JSONB, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    UniqueConstraint("task_id", "revision", name="partner_task_history_revision"),
)
partner_task_submissions = Table(
    "partner_task_submissions",
    metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("da_core.partner_tasks.id"), primary_key=True),
    Column("submission_revision", BigInteger, primary_key=True),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("text", String(10000), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("submission_revision>=1"),
)
partner_task_results = Table(
    "partner_task_results",
    metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("da_core.partner_tasks.id"), primary_key=True),
    Column("submission_revision", BigInteger, primary_key=True),
    Column("link_id", UUID(as_uuid=True), primary_key=True),
    Column("version_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["link_id", "version_id", "task_id"],
        [
            "da_core.document_links.id",
            "da_core.document_links.version_id",
            "da_core.document_links.partner_task_id",
        ],
    ),
    ForeignKeyConstraint(
        ["task_id", "submission_revision"],
        [
            "da_core.partner_task_submissions.task_id",
            "da_core.partner_task_submissions.submission_revision",
        ],
    ),
    CheckConstraint("submission_revision>=1", name="partner_task_submission_revision"),
)
