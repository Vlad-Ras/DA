"""Add order drafts, permanent numbers, fields and business history."""

from alembic import op
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0002_m2"
down_revision = "0001_m1"
branch_labels = None
depends_on = None
S = "da_core"


def upgrade() -> None:
    op.create_table(
        "workflow_field_definitions",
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
        schema=S,
    )
    op.create_table(
        "order_number_policy",
        Column("singleton", SmallInteger, primary_key=True),
        Column("policy", JSONB, nullable=False),
        Column("revision", BigInteger, nullable=False, server_default="1"),
        CheckConstraint("singleton = 1", name="order_number_policy_singleton"),
        CheckConstraint("revision >= 1", name="order_number_policy_revision"),
        schema=S,
    )
    op.execute("""
        INSERT INTO da_core.order_number_policy (singleton, policy)
        VALUES (1, jsonb_build_object(
            'prefix','DA','separator','-','year',true,'month',false,'width',6,'reset','year'
        ))
    """)
    op.create_table(
        "order_number_policy_history",
        Column("revision", BigInteger, primary_key=True),
        Column("actor_id", UUID(as_uuid=True), nullable=False),
        Column("key_hash", String(64), nullable=False),
        Column("request_hash", String(64), nullable=False),
        UniqueConstraint("actor_id", "key_hash", name="order_number_policy_idempotency"),
        Column("occurred_at", DateTime(timezone=True), nullable=False),
        Column("correlation_id", UUID(as_uuid=True), nullable=False),
        Column("before", JSONB, nullable=False),
        Column("after", JSONB, nullable=False),
        schema=S,
    )
    op.create_table(
        "order_number_sequences",
        Column("period", String(16), primary_key=True),
        Column("counter", BigInteger, nullable=False),
        CheckConstraint("counter >= 1", name="order_number_counter_positive"),
        schema=S,
    )
    op.create_table(
        "order_number_registry",
        Column("number", String(128), primary_key=True),
        Column("order_id", UUID(as_uuid=True), nullable=False, unique=True),
        UniqueConstraint("number", "order_id", name="order_number_identity"),
        Column("allocated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        schema=S,
    )
    op.create_table(
        "orders",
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
        Column("created_by", UUID(as_uuid=True), nullable=False),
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
        CheckConstraint("state = 'draft'", name="order_m2_draft_only"),
        CheckConstraint(
            "deadline_at IS NULL OR deadline_date IS NULL", name="order_deadline_one_kind"
        ),
        schema=S,
    )
    op.create_index("ix_da_core_orders_created_by", "orders", ["created_by"], schema=S)
    op.create_table(
        "order_participants",
        Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
        Column("user_id", UUID(as_uuid=True), primary_key=True),
        Column("kind", String(16), nullable=False),
        CheckConstraint("kind IN ('employee','client','partner')", name="order_participant_kind"),
        schema=S,
    )
    op.create_index(
        "order_participants_user_idx",
        "order_participants",
        ["user_id", "kind", "order_id"],
        schema=S,
    )
    op.create_index(
        "order_primary_client_unique",
        "order_participants",
        ["order_id"],
        unique=True,
        postgresql_where=text("kind = 'client'"),
        schema=S,
    )
    op.create_table(
        "order_fields",
        Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), primary_key=True),
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("position", BigInteger, nullable=False),
        Column("definition", JSONB, nullable=False),
        Column("value", JSONB(none_as_null=True), nullable=True),
        CheckConstraint("position >= 0", name="order_field_position"),
        CheckConstraint(
            "coalesce(definition->>'id' = id::text, false)", name="order_field_definition_id"
        ),
        schema=S,
    )
    op.create_table(
        "order_history",
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
        Column("actor_id", UUID(as_uuid=True), nullable=False),
        Column("action", String(128), nullable=False),
        Column("occurred_at", DateTime(timezone=True), nullable=False),
        Column("correlation_id", UUID(as_uuid=True), nullable=False),
        Column("before", JSONB(none_as_null=True), nullable=True),
        Column("after", JSONB, nullable=False),
        schema=S,
    )
    op.create_index("ix_da_core_order_history_order_id", "order_history", ["order_id"], schema=S)
    # A saved M1 workflow idempotency record continues to reference its workflow.
    op.alter_column("idempotency_keys", "object_id", nullable=True, schema=S)
    op.add_column(
        "idempotency_keys",
        Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=True),
        schema=S,
    )
    op.add_column("outbox_events", Column("last_error", String(64), nullable=True), schema=S)
    op.create_index(
        "outbox_pending_due_idx",
        "outbox_events",
        ["next_attempt_at", "event_id"],
        postgresql_where=text("delivered_at IS NULL"),
        schema=S,
    )
    op.create_check_constraint(
        "idempotency_one_resource",
        "idempotency_keys",
        "(object_id IS NOT NULL) <> (order_id IS NOT NULL)",
        schema=S,
    )
    op.execute("""
        CREATE TRIGGER immutable_order_number_policy_history BEFORE UPDATE OR DELETE
        ON da_core.order_number_policy_history FOR EACH ROW
        EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE TRIGGER immutable_order_history BEFORE UPDATE OR DELETE
        ON da_core.order_history FOR EACH ROW EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE TRIGGER immutable_order_number_registry BEFORE UPDATE OR DELETE
        ON da_core.order_number_registry FOR EACH ROW
        EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_order_identity() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Orders are removed by tombstone only';
            END IF;
            IF ROW(OLD.id, OLD.number, OLD.created_by, OLD.created_at)
               IS DISTINCT FROM ROW(NEW.id, NEW.number, NEW.created_by, NEW.created_at) THEN
                RAISE EXCEPTION 'Order identity is immutable';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_order_identity BEFORE UPDATE OR DELETE
        ON da_core.orders FOR EACH ROW EXECUTE FUNCTION da_core.guard_order_identity()
    """)


def downgrade() -> None:
    raise RuntimeError("Destructive downgrade is not supported; use reviewed recovery")
