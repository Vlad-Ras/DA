"""Client inquiries, independent idempotency and coordinated notification scopes."""

from alembic import op

revision = "0007_inquiries"
down_revision = "0006_partner_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE da_core.inquiries (
            id uuid PRIMARY KEY, customer_id uuid NOT NULL, assignee_id uuid,
            title varchar(256) NOT NULL, text varchar(10000) NOT NULL,
            state varchar(24) NOT NULL CHECK(state IN
                ('new','accepted','awaiting_customer','rejected','linked')),
            linked_order_id uuid REFERENCES da_core.orders(id),
            revision bigint NOT NULL CHECK(revision>=1),
            created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
            CHECK((state='linked')=(linked_order_id IS NOT NULL)),
            CHECK((state='new')=(assignee_id IS NULL)),
            CHECK(length(btrim(title))>0 AND length(btrim(text))>0)
        )
    """)
    op.execute("CREATE INDEX inquiry_customer_idx ON da_core.inquiries(customer_id,created_at,id)")
    op.execute(
        "CREATE INDEX inquiry_triage_idx ON da_core.inquiries(assignee_id,state,created_at,id)"
    )
    op.execute("CREATE INDEX inquiry_order_idx ON da_core.inquiries(linked_order_id)")
    op.execute("""
        CREATE TABLE da_core.inquiry_history (
            id uuid PRIMARY KEY, inquiry_id uuid NOT NULL REFERENCES da_core.inquiries(id),
            revision bigint NOT NULL, actor_id uuid NOT NULL, actor_kind varchar(16) NOT NULL,
            action varchar(16) NOT NULL, text varchar(10000),
            before_state varchar(24), after_state varchar(24) NOT NULL,
            occurred_at timestamptz NOT NULL, correlation_id uuid NOT NULL,
            CONSTRAINT inquiry_history_revision UNIQUE(inquiry_id,revision)
        )
    """)
    op.execute("""
        CREATE TRIGGER immutable_inquiry_history BEFORE UPDATE OR DELETE
        ON da_core.inquiry_history FOR EACH ROW EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_inquiry() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Inquiry history must be retained'; END IF;
            IF ROW(OLD.id,OLD.customer_id,OLD.title,OLD.text,OLD.created_at)
                IS DISTINCT FROM ROW(NEW.id,NEW.customer_id,NEW.title,NEW.text,NEW.created_at)
                OR (OLD.assignee_id IS NOT NULL
                    AND NEW.assignee_id IS DISTINCT FROM OLD.assignee_id)
                OR OLD.state IN ('linked','rejected') OR NEW.revision<>OLD.revision+1
            THEN RAISE EXCEPTION 'Inquiry identity, ownership and terminal states are immutable';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_inquiry BEFORE UPDATE OR DELETE ON da_core.inquiries
        FOR EACH ROW EXECUTE FUNCTION da_core.guard_inquiry()
    """)
    op.execute("""
        ALTER TABLE da_core.idempotency_keys
        ADD COLUMN inquiry_id uuid REFERENCES da_core.inquiries(id),
        DROP CONSTRAINT idempotency_one_resource,
        ADD CONSTRAINT idempotency_one_resource
            CHECK(num_nonnulls(object_id,order_id,inquiry_id)=1)
    """)
    op.execute("""
        ALTER TABLE da_core.notification_outbox
        ALTER COLUMN order_id DROP NOT NULL,
        ADD COLUMN inquiry_id uuid REFERENCES da_core.inquiries(id),
        ADD COLUMN partner_task_id uuid REFERENCES da_core.partner_tasks(id),
        ADD CONSTRAINT notification_subject_one CHECK(num_nonnulls(order_id,inquiry_id)=1),
        ADD CHECK(partner_task_id IS NULL OR order_id IS NOT NULL)
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_notification_subject() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF ROW(OLD.inquiry_id,OLD.partner_task_id)
               IS DISTINCT FROM ROW(NEW.inquiry_id,NEW.partner_task_id)
            THEN RAISE EXCEPTION 'Notification subject is immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_subject BEFORE UPDATE
        ON da_core.notification_outbox FOR EACH ROW
        EXECUTE FUNCTION da_core.guard_notification_subject()
    """)


def downgrade() -> None:
    raise RuntimeError("Client inquiry and notification history must be retained")
