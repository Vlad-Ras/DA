"""Preserve published production versions independently of the mutable drafts."""

from alembic import op
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0003_m3"
down_revision = "0002_m2"
branch_labels = None
depends_on = None
S = "da_core"


def upgrade() -> None:
    op.add_column(
        "workflow_draft_stages",
        Column("required", Boolean, nullable=False, server_default="true"),
        schema=S,
    )
    # NULL denotes the legacy ordered sequence, distinct from an explicitly empty graph edge list.
    op.add_column("workflow_draft_stages", Column("dependencies", JSONB), schema=S)
    op.add_column(
        "workflow_draft_stages",
        Column("readiness", JSONB, nullable=False, server_default='["manual"]'),
        schema=S,
    )
    op.create_table(
        "workflow_versions",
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
        schema=S,
    )
    op.execute("""
        CREATE FUNCTION da_core.guard_workflow_version() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'published workflow version is immutable';
        END
        $$;
        """)
    op.execute("""
        CREATE TRIGGER workflow_version_immutable
        BEFORE UPDATE OR DELETE ON da_core.workflow_versions
        FOR EACH ROW EXECUTE FUNCTION da_core.guard_workflow_version();
        """)

    op.add_column("orders", Column("workflow_id", UUID(as_uuid=True)), schema=S)
    op.add_column("orders", Column("workflow_version_id", UUID(as_uuid=True)), schema=S)
    op.add_column("orders", Column("blocked_at", DateTime(timezone=True)), schema=S)
    op.drop_constraint("order_m2_draft_only", "orders", type_="check", schema=S)
    op.create_check_constraint(
        "order_state_valid",
        "orders",
        "state IN ('draft','active','paused','completed','delivered','cancelled')",
        schema=S,
    )
    op.create_foreign_key(
        "order_version_fk",
        "orders",
        "workflow_versions",
        ["workflow_id", "workflow_version_id"],
        ["workflow_id", "id"],
        source_schema=S,
        referent_schema=S,
    )
    op.create_check_constraint(
        "order_version_pair",
        "orders",
        "(workflow_id IS NULL) = (workflow_version_id IS NULL)",
        schema=S,
    )
    op.create_table(
        "order_stages",
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
        Column("template_stage_id", UUID(as_uuid=True), nullable=True),
        Column("name", String(128), nullable=False),
        Column("external_status", String(128), nullable=False),
        Column("position", BigInteger, nullable=False),
        Column("required", Boolean, nullable=False),
        Column("readiness", JSONB, nullable=False),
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
            "state IN ('pending','ready','in_progress','completed','skipped')",
            name="order_stage_state",
        ),
        CheckConstraint("NOT accepted OR assignee_id IS NOT NULL", name="order_stage_acceptance"),
        CheckConstraint("state <> 'skipped' OR NOT required", name="order_stage_required"),
        CheckConstraint(
            "deadline_at IS NULL OR deadline_date IS NULL", name="stage_deadline_one_kind"
        ),
        schema=S,
    )
    op.create_index(
        "order_stage_active_position",
        "order_stages",
        ["order_id", "position"],
        unique=True,
        postgresql_where=text("retired_at IS NULL"),
        schema=S,
    )
    op.create_index(
        "order_stage_executor",
        "order_stages",
        ["assignee_id", "order_id"],
        postgresql_where=text("retired_at IS NULL"),
        schema=S,
    )
    op.create_table(
        "stage_dependencies",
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
        schema=S,
    )
    op.create_table(
        "order_relations",
        Column("source_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
        Column("target_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
        Column("reason", String(4000), nullable=False),
        CheckConstraint("source_id <> target_id", name="correction_not_self"),
        CheckConstraint("length(btrim(reason)) > 0", name="correction_reason"),
        UniqueConstraint("target_id", name="correction_one_source"),
        schema=S,
    )


def downgrade() -> None:
    raise RuntimeError("Published workflow versions must be retained; use reviewed recovery")
