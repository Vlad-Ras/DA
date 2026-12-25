"""Explicit partner task ownership; old partner scope stays hidden until linked."""

from alembic import op

revision = "0006_partner_tasks"
down_revision = "0005_m6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE da_core.partner_tasks (
            id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES da_core.orders(id),
            stage_id uuid, partner_id uuid NOT NULL,
            title varchar(256) NOT NULL CHECK(length(btrim(title))>0),
            instructions varchar(10000) NOT NULL,
            requires_material boolean NOT NULL DEFAULT true,
            state varchar(16) NOT NULL CHECK(state IN
                ('assigned','accepted','declined','submitted','rework','completed','withdrawn')),
            deadline_at timestamptz, deadline_date date,
            revision bigint NOT NULL DEFAULT 1 CHECK(revision>=1),
            created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT partner_task_scope_identity UNIQUE(order_id,id,partner_id),
            FOREIGN KEY(order_id,stage_id) REFERENCES da_core.order_stages(order_id,id),
            CHECK(deadline_at IS NULL OR deadline_date IS NULL)
        )
    """)
    op.execute(
        "CREATE INDEX partner_task_order_idx ON da_core.partner_tasks(order_id,partner_id,state)"
    )
    op.execute("""
        CREATE INDEX partner_task_recipient_idx
        ON da_core.partner_tasks(partner_id,state,created_at,id)
    """)
    op.execute("""
        CREATE TABLE da_core.partner_task_history (
            id uuid PRIMARY KEY, task_id uuid NOT NULL REFERENCES da_core.partner_tasks(id),
            revision bigint NOT NULL, actor_id uuid NOT NULL, action varchar(64) NOT NULL,
            reason varchar(4000), before jsonb, after jsonb NOT NULL,
            occurred_at timestamptz NOT NULL, correlation_id uuid NOT NULL,
            CONSTRAINT partner_task_history_revision UNIQUE(task_id,revision)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.partner_task_submissions (
            task_id uuid NOT NULL REFERENCES da_core.partner_tasks(id),
            submission_revision bigint NOT NULL CHECK(submission_revision>=1),
            actor_id uuid NOT NULL, text varchar(10000), created_at timestamptz NOT NULL,
            PRIMARY KEY(task_id,submission_revision)
        )
    """)
    op.execute("""
        CREATE TABLE da_core.partner_task_results (
            task_id uuid NOT NULL REFERENCES da_core.partner_tasks(id),
            submission_revision bigint NOT NULL CHECK(submission_revision>=1),
            link_id uuid NOT NULL, version_id uuid NOT NULL, created_at timestamptz NOT NULL,
            PRIMARY KEY(task_id,submission_revision,link_id),
            FOREIGN KEY(task_id,submission_revision)
                REFERENCES da_core.partner_task_submissions(task_id,submission_revision),
            FOREIGN KEY(link_id,version_id) REFERENCES da_core.document_links(id,version_id)
        )
    """)
    # Explicit task scope can be absent only for old staff-only rows or non-partner content.
    for name in ("document_links", "order_comments"):
        op.execute(f"""
            ALTER TABLE da_core.{name}
            ADD COLUMN partner_task_id uuid,
            ADD FOREIGN KEY(order_id,partner_task_id,partner_id)
            REFERENCES da_core.partner_tasks(order_id,id,partner_id),
            ADD CHECK(partner_task_id IS NULL OR partner_id IS NOT NULL)
        """)
        op.execute(f"""
            CREATE INDEX {name}_partner_task_idx ON da_core.{name}(partner_task_id,partner_id)
        """)
    op.execute("""
        CREATE FUNCTION da_core.guard_partner_binding() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF OLD.partner_task_id IS NOT NULL
                AND NEW.partner_task_id IS DISTINCT FROM OLD.partner_task_id
            THEN RAISE EXCEPTION 'Partner task scope is immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    for name in ("document_links", "order_comments"):
        op.execute(f"""
            CREATE TRIGGER immutable_partner_binding BEFORE UPDATE ON da_core.{name}
            FOR EACH ROW EXECUTE FUNCTION da_core.guard_partner_binding()
        """)
    op.execute("DROP INDEX da_core.document_active_unique")
    op.execute("""
        CREATE UNIQUE INDEX document_active_unique
        ON da_core.document_links(order_id,stage_id,file_id,version_id,
                                 category,group_name,partner_id,partner_task_id)
        NULLS NOT DISTINCT WHERE state IN ('pending','active')
    """)
    op.execute("""
        ALTER TABLE da_core.document_links ADD CONSTRAINT document_task_version_identity
        UNIQUE(id,version_id,partner_task_id)
    """)
    op.execute("""
        ALTER TABLE da_core.partner_task_results ADD FOREIGN KEY(link_id,version_id,task_id)
        REFERENCES da_core.document_links(id,version_id,partner_task_id)
    """)
    for table in ("partner_task_history", "partner_task_results", "partner_task_submissions"):
        op.execute(f"""
            CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE
            ON da_core.{table} FOR EACH ROW EXECUTE FUNCTION da_core.reject_history_change()
        """)
    op.execute("""
        CREATE FUNCTION da_core.guard_partner_task() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Task history must be retained'; END IF;
            IF ROW(OLD.id,OLD.order_id,OLD.stage_id,OLD.partner_id,OLD.created_by,OLD.created_at)
                IS DISTINCT FROM
                ROW(NEW.id,NEW.order_id,NEW.stage_id,NEW.partner_id,NEW.created_by,NEW.created_at)
                OR NEW.revision<>OLD.revision+1 OR OLD.state='withdrawn'
            THEN RAISE EXCEPTION 'Task identity, revision and withdrawal are immutable'; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER immutable_partner_task BEFORE UPDATE OR DELETE
        ON da_core.partner_tasks FOR EACH ROW EXECUTE FUNCTION da_core.guard_partner_task()
    """)


def downgrade() -> None:
    raise RuntimeError("Partner task and result history must be retained")
