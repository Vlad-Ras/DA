"""Add logical document links, immutable approvals and isolated discussions."""

from alembic import op

revision = "0004_m5"
down_revision = "0003_m3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("workflow_draft_stages", "order_stages"):
        op.execute(f"""
            ALTER TABLE da_core.{table}
            ADD COLUMN approval_mode varchar(16)
            CHECK(approval_mode IN ('none','employee','client','both'))
        """)
    op.execute("""
        CREATE TABLE da_core.document_links (
            id uuid PRIMARY KEY,
            order_id uuid NOT NULL REFERENCES da_core.orders(id),
            stage_id uuid,
            file_id uuid NOT NULL, version_id uuid NOT NULL,
            category varchar(16) NOT NULL, group_name varchar(128), required boolean NOT NULL,
            visible_internal boolean NOT NULL, visible_client boolean NOT NULL, partner_id uuid,
            approval_mode varchar(16) NOT NULL, state varchar(16) NOT NULL,
            file_size bigint, sha256 varchar(64),
            file_visibility varchar(16), file_name varchar(255),
            replaces_id uuid, replaces_revision bigint, created_by uuid NOT NULL,
            revision bigint NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            retired_at timestamptz,
            CONSTRAINT document_order_identity UNIQUE(order_id,id),
            CONSTRAINT document_version_identity UNIQUE(id,version_id),
            CONSTRAINT document_stage_fk FOREIGN KEY(order_id,stage_id)
                REFERENCES da_core.order_stages(order_id,id),
            CONSTRAINT document_replacement_fk FOREIGN KEY(order_id,replaces_id)
                REFERENCES da_core.document_links(order_id,id),
            CONSTRAINT document_not_self_replace CHECK(id IS DISTINCT FROM replaces_id),
            CONSTRAINT document_replacement_revision CHECK(
                (replaces_id IS NULL) = (replaces_revision IS NULL)
                AND (replaces_revision IS NULL OR replaces_revision >= 1)
            ),
            CONSTRAINT document_category CHECK(
                category IN ('initial','working','partner','final','other')),
            CONSTRAINT document_approval_mode CHECK(
                approval_mode IN ('none','employee','client','both')),
            CONSTRAINT document_state CHECK(state IN ('pending','active','retired','cancelled')),
            CONSTRAINT document_audience CHECK(
                visible_internal OR visible_client OR partner_id IS NOT NULL),
            CONSTRAINT document_revision CHECK(revision>=1),
            CONSTRAINT document_receipt CHECK((
                state IN ('active','retired') AND file_size BETWEEN 5000 AND 5000000000
                AND sha256 ~ '^[a-f0-9]{64}$' AND file_visibility IN ('internal','external')
                AND file_name IS NOT NULL
            ) IS TRUE OR (
                state IN ('pending','cancelled') AND file_size IS NULL AND sha256 IS NULL
                AND file_visibility IS NULL AND file_name IS NULL
            )),
            CONSTRAINT document_retirement CHECK((state='retired')=(retired_at IS NOT NULL)),
            CONSTRAINT document_physical_visibility CHECK(
                file_visibility IS DISTINCT FROM 'internal' OR
                (NOT visible_client AND partner_id IS NULL)
            )
        )
    """)
    op.execute("""
        CREATE INDEX document_order_stage_idx ON da_core.document_links(order_id,stage_id,state)
    """)
    op.execute("""
        CREATE INDEX document_protection_idx ON da_core.document_links(file_id,version_id,state)
    """)
    op.execute("""
        CREATE UNIQUE INDEX document_active_unique
        ON da_core.document_links(order_id,stage_id,file_id,version_id,
                                 category,group_name,partner_id)
        NULLS NOT DISTINCT WHERE state IN ('pending','active')
    """)
    op.execute("""
        CREATE TABLE da_core.document_history (
            id uuid PRIMARY KEY, order_id uuid NOT NULL, link_id uuid NOT NULL,
            actor_id uuid NOT NULL, action varchar(64) NOT NULL,
            occurred_at timestamptz NOT NULL, correlation_id uuid NOT NULL,
            before jsonb, after jsonb NOT NULL,
            CONSTRAINT document_history_link_fk FOREIGN KEY(order_id,link_id)
                REFERENCES da_core.document_links(order_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX document_history_link_idx ON da_core.document_history(link_id,occurred_at,id)
    """)
    op.execute("""
        CREATE TABLE da_core.document_approvals (
            id uuid PRIMARY KEY, link_id uuid NOT NULL, version_id uuid NOT NULL,
            actor_id uuid NOT NULL, role varchar(16) NOT NULL, decision varchar(16) NOT NULL,
            revision bigint NOT NULL, reason varchar(4000),
            occurred_at timestamptz NOT NULL, correlation_id uuid NOT NULL,
            CONSTRAINT approval_version_fk FOREIGN KEY(link_id,version_id)
                REFERENCES da_core.document_links(id,version_id),
            CONSTRAINT approval_revision_unique UNIQUE(link_id,revision),
            CONSTRAINT approval_role CHECK(role IN ('employee','client')),
            CONSTRAINT approval_decision CHECK(decision IN ('approved','rejected')),
            CONSTRAINT approval_revision CHECK(revision>=1)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.order_comments (
            id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES da_core.orders(id),
            stage_id uuid, author_id uuid NOT NULL, audience varchar(16) NOT NULL,
            partner_id uuid, body varchar(10000) NOT NULL,
            revision bigint NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(), deleted_at timestamptz,
            CONSTRAINT comment_order_identity UNIQUE(order_id,id),
            CONSTRAINT comment_stage_fk FOREIGN KEY(order_id,stage_id)
                REFERENCES da_core.order_stages(order_id,id),
            CONSTRAINT comment_audience CHECK(audience IN ('internal','client','partner')),
            CONSTRAINT comment_partner_scope CHECK((audience='partner')=(partner_id IS NOT NULL)),
            CONSTRAINT comment_body CHECK(length(btrim(body))>0),
            CONSTRAINT comment_revision CHECK(revision>=1)
        )
    """)
    op.execute("""
        CREATE INDEX comment_scope_idx
        ON da_core.order_comments(order_id,audience,partner_id,created_at,id)
    """)
    op.execute("""
        CREATE TABLE da_core.comment_attachments (
            order_id uuid NOT NULL, comment_id uuid NOT NULL, link_id uuid NOT NULL,
            PRIMARY KEY(comment_id,link_id),
            CONSTRAINT attachment_comment_fk FOREIGN KEY(order_id,comment_id)
                REFERENCES da_core.order_comments(order_id,id),
            CONSTRAINT attachment_link_fk FOREIGN KEY(order_id,link_id)
                REFERENCES da_core.document_links(order_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.comment_history (
            id uuid PRIMARY KEY,
            comment_id uuid NOT NULL REFERENCES da_core.order_comments(id),
            actor_id uuid NOT NULL, revision bigint NOT NULL, action varchar(64) NOT NULL,
            occurred_at timestamptz NOT NULL, correlation_id uuid NOT NULL,
            before jsonb, after jsonb NOT NULL,
            CONSTRAINT comment_history_revision UNIQUE(comment_id,revision)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.notification_outbox (
            event_id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES da_core.orders(id),
            object_id uuid NOT NULL, actor_id uuid NOT NULL, kind varchar(64) NOT NULL,
            audience varchar(16) NOT NULL, partner_id uuid, occurred_at timestamptz NOT NULL,
            correlation_id uuid NOT NULL, attempts bigint NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz,
            CONSTRAINT notification_audience CHECK(audience IN ('internal','client','partner')),
            CONSTRAINT notification_partner_scope CHECK(
                (audience='partner')=(partner_id IS NOT NULL)),
            CONSTRAINT notification_attempts CHECK(attempts>=0)
        )
    """)
    op.execute("""
        CREATE INDEX notification_pending_idx
        ON da_core.notification_outbox(next_attempt_at,event_id)
        WHERE delivered_at IS NULL
    """)
    for table in ("document_history", "document_approvals", "comment_history"):
        op.execute(f"""
            CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE ON da_core.{table}
            FOR EACH ROW EXECUTE FUNCTION da_core.reject_history_change()
        """)
    op.execute("""
        CREATE FUNCTION da_core.guard_document_identity() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN
                RAISE EXCEPTION 'Document links are retained';
            END IF;
            IF ROW(OLD.id,OLD.order_id,OLD.stage_id,OLD.file_id,OLD.version_id,
                   OLD.created_by,OLD.created_at,OLD.replaces_id,OLD.replaces_revision,OLD.approval_mode)
                IS DISTINCT FROM ROW(NEW.id,NEW.order_id,NEW.stage_id,NEW.file_id,NEW.version_id,
                   NEW.created_by,NEW.created_at,NEW.replaces_id,
                   NEW.replaces_revision,NEW.approval_mode) THEN
                RAISE EXCEPTION 'Document version identity is immutable';
            END IF;
            IF OLD.state IN ('active','retired') AND ROW(OLD.file_size,OLD.sha256,
                   OLD.file_visibility,OLD.file_name) IS DISTINCT FROM ROW(NEW.file_size,NEW.sha256,
                   NEW.file_visibility,NEW.file_name) THEN
                RAISE EXCEPTION 'Confirmed version receipt is immutable';
            END IF;
            IF OLD.state<>NEW.state AND NOT (
                OLD.state='pending' AND NEW.state IN ('active','cancelled')
                OR OLD.state='active' AND NEW.state='retired'
            ) THEN
                RAISE EXCEPTION 'Invalid document lifecycle';
            END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_document_identity BEFORE UPDATE OR DELETE ON da_core.document_links
        FOR EACH ROW EXECUTE FUNCTION da_core.guard_document_identity()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_comment_identity() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Comments are removed by tombstone only'; END IF;
            IF OLD.deleted_at IS NOT NULL OR ROW(OLD.id,OLD.order_id,OLD.stage_id,
                OLD.author_id,OLD.audience,OLD.partner_id,OLD.created_at) IS DISTINCT FROM
                ROW(NEW.id,NEW.order_id,NEW.stage_id,NEW.author_id,NEW.audience,NEW.partner_id,NEW.created_at)
            THEN RAISE EXCEPTION 'Comment identity and deleted content are immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_comment_identity BEFORE UPDATE OR DELETE ON da_core.order_comments
        FOR EACH ROW EXECUTE FUNCTION da_core.guard_comment_identity()
    """)
    op.execute("""
        CREATE FUNCTION da_core.guard_notification_event() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Notification event cannot be removed'; END IF;
            IF ROW(OLD.event_id,OLD.order_id,OLD.object_id,OLD.actor_id,OLD.kind,OLD.audience,
                   OLD.partner_id,OLD.occurred_at,OLD.correlation_id)
                IS DISTINCT FROM ROW(NEW.event_id,NEW.order_id,NEW.object_id,NEW.actor_id,NEW.kind,
                   NEW.audience,NEW.partner_id,NEW.occurred_at,NEW.correlation_id)
            THEN RAISE EXCEPTION 'Notification facts are immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_notification_facts BEFORE UPDATE OR DELETE
        ON da_core.notification_outbox
        FOR EACH ROW EXECUTE FUNCTION da_core.guard_notification_event()
    """)


def downgrade() -> None:
    raise RuntimeError("Document and discussion history must be retained")
