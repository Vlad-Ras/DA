"""Add isolated user preferences and durable per-recipient notification inbox."""

from alembic import op

revision = "0005_m6"
down_revision = "0004_m5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE da_core.notification_outbox "
        "ADD COLUMN target_snapshot boolean NOT NULL DEFAULT false"
    )
    op.execute("""
        CREATE TABLE da_core.notification_targets (
            event_id uuid NOT NULL REFERENCES da_core.notification_outbox(event_id),
            user_id uuid NOT NULL,
            PRIMARY KEY(event_id,user_id)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.notification_inbox (
            event_id uuid NOT NULL, user_id uuid NOT NULL,
            delivered_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            PRIMARY KEY(event_id,user_id),
            FOREIGN KEY (event_id,user_id)
                REFERENCES da_core.notification_targets(event_id,user_id)
        )
    """)
    op.execute("""
        CREATE INDEX notification_recipient_idx ON da_core.notification_inbox(user_id,event_id)
    """)
    op.execute("""
        CREATE TABLE da_core.user_preferences (
            user_id uuid PRIMARY KEY, revision bigint NOT NULL CHECK(revision>=1),
            data jsonb NOT NULL, updated_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_targets BEFORE UPDATE OR DELETE
        ON da_core.notification_targets FOR EACH ROW
        EXECUTE FUNCTION da_core.reject_history_change()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_notification_target_insert() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF (SELECT target_snapshot FROM da_core.notification_outbox
                WHERE event_id=NEW.event_id FOR UPDATE) THEN
                RAISE EXCEPTION 'Recipients are already sealed';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_target_insert BEFORE INSERT
        ON da_core.notification_targets FOR EACH ROW
        EXECUTE FUNCTION da_core.guard_notification_target_insert()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_notification_inbox() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Notification history must be retained'; END IF;
            IF ROW(OLD.event_id,OLD.user_id,OLD.delivered_at)
                IS DISTINCT FROM ROW(NEW.event_id,NEW.user_id,NEW.delivered_at)
            THEN RAISE EXCEPTION 'Notification identity is immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_inbox BEFORE UPDATE OR DELETE
        ON da_core.notification_inbox FOR EACH ROW
        EXECUTE FUNCTION da_core.guard_notification_inbox()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_notification_target_snapshot() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF OLD.target_snapshot AND NOT NEW.target_snapshot THEN
                RAISE EXCEPTION 'Notification recipient snapshot cannot be reset';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_target_snapshot BEFORE UPDATE
        ON da_core.notification_outbox FOR EACH ROW
        EXECUTE FUNCTION da_core.guard_notification_target_snapshot()
    """)


def downgrade() -> None:
    raise RuntimeError("Notification history and user preferences must be retained")
