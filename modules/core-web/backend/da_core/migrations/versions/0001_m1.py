"""Initial, additive workflow foundation."""

from alembic import op
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001_m1"
down_revision = None
branch_labels = None
depends_on = None
S = "da_core"


def upgrade() -> None:
    op.create_table(
        "workflow_templates",
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("name", String(128), nullable=False),
        Column("archived", Boolean, nullable=False, server_default="false"),
        Column("revision", BigInteger, nullable=False, server_default="1"),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint("length(btrim(name)) > 0", name="workflow_name_nonempty"),
        CheckConstraint("revision >= 1", name="workflow_revision_positive"),
        schema=S,
    )
    op.create_table(
        "workflow_draft_stages",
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
        UniqueConstraint("workflow_id", "position", name="workflow_stage_position_unique"),
        CheckConstraint("position >= 0", name="stage_position_nonnegative"),
        CheckConstraint("length(btrim(name)) > 0", name="stage_name_nonempty"),
        CheckConstraint("length(btrim(external_status)) > 0", name="stage_status_nonempty"),
        schema=S,
    )
    op.create_table(
        "workflow_history",
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column(
            "workflow_id",
            UUID(as_uuid=True),
            ForeignKey("da_core.workflow_templates.id"),
            nullable=False,
        ),
        Column("actor_id", UUID(as_uuid=True), nullable=False),
        Column("action", String(128), nullable=False),
        Column("occurred_at", DateTime(timezone=True), nullable=False),
        Column("correlation_id", UUID(as_uuid=True), nullable=False),
        Column("snapshot", JSONB, nullable=False),
        schema=S,
    )
    op.create_index(
        "ix_da_core_workflow_history_workflow_id", "workflow_history", ["workflow_id"], schema=S
    )
    op.create_table(
        "outbox_events",
        Column("event_id", UUID(as_uuid=True), primary_key=True),
        Column("actor_id", UUID(as_uuid=True), nullable=False),
        Column("object_type", String(64), nullable=False),
        Column("object_id", UUID(as_uuid=True), nullable=False),
        Column("action", String(128), nullable=False),
        Column("result", String(16), nullable=False),
        Column("occurred_at", DateTime(timezone=True), nullable=False),
        Column("correlation_id", UUID(as_uuid=True), nullable=False),
        Column("attempts", Integer, nullable=False, server_default="0"),
        Column(
            "next_attempt_at", DateTime(timezone=True), nullable=False, server_default=func.now()
        ),
        Column("delivered_at", DateTime(timezone=True), nullable=True),
        CheckConstraint("attempts >= 0", name="outbox_attempts_nonnegative"),
        CheckConstraint("result IN ('success', 'failure')", name="outbox_result_valid"),
        schema=S,
    )
    op.create_table(
        "idempotency_keys",
        Column("actor_id", UUID(as_uuid=True), primary_key=True),
        Column("operation", String(128), primary_key=True),
        Column("key_hash", String(64), primary_key=True),
        Column("request_hash", String(64), nullable=False),
        Column(
            "object_id",
            UUID(as_uuid=True),
            ForeignKey("da_core.workflow_templates.id"),
            nullable=False,
        ),
        Column("response", JSONB, nullable=False),
        Column("etag", String(256), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        schema=S,
    )
    # A subsequent deploy may reapply standard DML grants. Keep business
    # history immutable even then, except via an explicitly reviewed migration.
    op.execute("""
        CREATE FUNCTION da_core.reject_history_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'Business history is immutable';
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_workflow_history BEFORE UPDATE OR DELETE
        ON da_core.workflow_history FOR EACH ROW
        EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_outbox_event() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Outbox event cannot be removed';
            END IF;
            IF ROW(OLD.event_id, OLD.actor_id, OLD.object_type, OLD.object_id,
                   OLD.action, OLD.result, OLD.occurred_at, OLD.correlation_id)
               IS DISTINCT FROM
               ROW(NEW.event_id, NEW.actor_id, NEW.object_type, NEW.object_id,
                   NEW.action, NEW.result, NEW.occurred_at, NEW.correlation_id) THEN
                RAISE EXCEPTION 'Outbox facts are immutable';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_outbox_facts BEFORE UPDATE OR DELETE
        ON da_core.outbox_events FOR EACH ROW
        EXECUTE FUNCTION da_core.guard_outbox_event()
    """)


def downgrade() -> None:
    raise RuntimeError("Destructive downgrade is not supported; use reviewed recovery")
