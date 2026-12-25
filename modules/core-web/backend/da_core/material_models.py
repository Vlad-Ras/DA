"""M5 persistence owned only by A; external IDs never reference B/D tables."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from da_core.models import metadata

document_links = Table(
    "document_links",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
    Column("stage_id", UUID(as_uuid=True), nullable=True),
    Column("file_id", UUID(as_uuid=True), nullable=False),
    Column("version_id", UUID(as_uuid=True), nullable=False),
    Column("category", String(16), nullable=False),
    Column("group_name", String(128), nullable=True),
    Column("required", Boolean, nullable=False),
    Column("visible_internal", Boolean, nullable=False),
    Column("visible_client", Boolean, nullable=False),
    Column("partner_id", UUID(as_uuid=True), nullable=True),
    Column("partner_task_id", UUID(as_uuid=True), nullable=True),
    Column("approval_mode", String(16), nullable=False),
    Column("state", String(16), nullable=False),
    Column("file_size", BigInteger, nullable=True),
    Column("sha256", String(64), nullable=True),
    Column("file_visibility", String(16), nullable=True),
    Column("file_name", String(255), nullable=True),
    Column("replaces_id", UUID(as_uuid=True), nullable=True),
    Column("replaces_revision", BigInteger, nullable=True),
    Column("created_by", UUID(as_uuid=True), nullable=False),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("retired_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("order_id", "id", name="document_order_identity"),
    UniqueConstraint("id", "version_id", name="document_version_identity"),
    ForeignKeyConstraint(
        ["order_id", "stage_id"],
        ["da_core.order_stages.order_id", "da_core.order_stages.id"],
        name="document_stage_fk",
    ),
    ForeignKeyConstraint(
        ["order_id", "replaces_id"],
        ["da_core.document_links.order_id", "da_core.document_links.id"],
        name="document_replacement_fk",
    ),
    CheckConstraint("id IS DISTINCT FROM replaces_id", name="document_not_self_replace"),
    CheckConstraint(
        "(replaces_id IS NULL) = (replaces_revision IS NULL) AND "
        "(replaces_revision IS NULL OR replaces_revision >= 1)",
        name="document_replacement_revision",
    ),
    CheckConstraint(
        "category IN ('initial','working','partner','final','other')", name="document_category"
    ),
    CheckConstraint(
        "approval_mode IN ('none','employee','client','both')", name="document_approval_mode"
    ),
    CheckConstraint("state IN ('pending','active','retired','cancelled')", name="document_state"),
    CheckConstraint(
        "visible_internal OR visible_client OR partner_id IS NOT NULL", name="document_audience"
    ),
    CheckConstraint("revision >= 1", name="document_revision"),
    CheckConstraint(
        """(
        state IN ('active','retired') AND file_size BETWEEN 5000 AND 5000000000
        AND sha256 ~ '^[a-f0-9]{64}$' AND file_visibility IN ('internal','external')
        AND file_name IS NOT NULL
    ) IS TRUE OR (
        state IN ('pending','cancelled') AND file_size IS NULL AND sha256 IS NULL
        AND file_visibility IS NULL AND file_name IS NULL
    )""",
        name="document_receipt",
    ),
    CheckConstraint("(state = 'retired') = (retired_at IS NOT NULL)", name="document_retirement"),
    CheckConstraint(
        "file_visibility IS DISTINCT FROM 'internal' OR "
        "(NOT visible_client AND partner_id IS NULL)",
        name="document_physical_visibility",
    ),
    Index("document_order_stage_idx", "order_id", "stage_id", "state"),
    Index("document_protection_idx", "file_id", "version_id", "state"),
    Index(
        "document_active_unique",
        "order_id",
        "stage_id",
        "file_id",
        "version_id",
        "category",
        "group_name",
        "partner_id",
        "partner_task_id",
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=text("state IN ('pending','active')"),
    ),
    ForeignKeyConstraint(
        ["order_id", "partner_task_id", "partner_id"],
        [
            "da_core.partner_tasks.order_id",
            "da_core.partner_tasks.id",
            "da_core.partner_tasks.partner_id",
        ],
    ),
    CheckConstraint("partner_task_id IS NULL OR partner_id IS NOT NULL"),
    UniqueConstraint("id", "version_id", "partner_task_id", name="document_task_version_identity"),
)
document_history = Table(
    "document_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), nullable=False),
    Column("link_id", UUID(as_uuid=True), nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("action", String(64), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("before", JSONB(none_as_null=True), nullable=True),
    Column("after", JSONB, nullable=False),
    ForeignKeyConstraint(
        ["order_id", "link_id"],
        ["da_core.document_links.order_id", "da_core.document_links.id"],
        name="document_history_link_fk",
    ),
    Index("document_history_link_idx", "link_id", "occurred_at", "id"),
)
document_approvals = Table(
    "document_approvals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("link_id", UUID(as_uuid=True), nullable=False),
    Column("version_id", UUID(as_uuid=True), nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("role", String(16), nullable=False),
    Column("decision", String(16), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("reason", String(4000), nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    ForeignKeyConstraint(
        ["link_id", "version_id"],
        ["da_core.document_links.id", "da_core.document_links.version_id"],
        name="approval_version_fk",
    ),
    UniqueConstraint("link_id", "revision", name="approval_revision_unique"),
    CheckConstraint("role IN ('employee','client')", name="approval_role"),
    CheckConstraint("decision IN ('approved','rejected')", name="approval_decision"),
    CheckConstraint("revision >= 1", name="approval_revision"),
)
order_comments = Table(
    "order_comments",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=False),
    Column("stage_id", UUID(as_uuid=True), nullable=True),
    Column("author_id", UUID(as_uuid=True), nullable=False),
    Column("audience", String(16), nullable=False),
    Column("partner_id", UUID(as_uuid=True), nullable=True),
    Column("partner_task_id", UUID(as_uuid=True), nullable=True),
    Column("body", String(10000), nullable=False),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("order_id", "id", name="comment_order_identity"),
    ForeignKeyConstraint(
        ["order_id", "stage_id"],
        ["da_core.order_stages.order_id", "da_core.order_stages.id"],
        name="comment_stage_fk",
    ),
    CheckConstraint("audience IN ('internal','client','partner')", name="comment_audience"),
    CheckConstraint(
        "(audience='partner') = (partner_id IS NOT NULL)", name="comment_partner_scope"
    ),
    CheckConstraint("length(btrim(body))>0", name="comment_body"),
    CheckConstraint("revision>=1", name="comment_revision"),
    Index("comment_scope_idx", "order_id", "audience", "partner_id", "created_at", "id"),
    ForeignKeyConstraint(
        ["order_id", "partner_task_id", "partner_id"],
        [
            "da_core.partner_tasks.order_id",
            "da_core.partner_tasks.id",
            "da_core.partner_tasks.partner_id",
        ],
    ),
    CheckConstraint("partner_task_id IS NULL OR partner_id IS NOT NULL"),
)
comment_attachments = Table(
    "comment_attachments",
    metadata,
    Column("order_id", UUID(as_uuid=True), nullable=False),
    Column("comment_id", UUID(as_uuid=True), primary_key=True),
    Column("link_id", UUID(as_uuid=True), primary_key=True),
    ForeignKeyConstraint(
        ["order_id", "comment_id"],
        ["da_core.order_comments.order_id", "da_core.order_comments.id"],
        name="attachment_comment_fk",
    ),
    ForeignKeyConstraint(
        ["order_id", "link_id"],
        ["da_core.document_links.order_id", "da_core.document_links.id"],
        name="attachment_link_fk",
    ),
)
comment_history = Table(
    "comment_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "comment_id", UUID(as_uuid=True), ForeignKey("da_core.order_comments.id"), nullable=False
    ),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("action", String(64), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("before", JSONB(none_as_null=True), nullable=True),
    Column("after", JSONB, nullable=False),
    UniqueConstraint("comment_id", "revision", name="comment_history_revision"),
)
notification_outbox = Table(
    "notification_outbox",
    metadata,
    Column("event_id", UUID(as_uuid=True), primary_key=True),
    Column("order_id", UUID(as_uuid=True), ForeignKey("da_core.orders.id"), nullable=True),
    Column("inquiry_id", UUID(as_uuid=True), ForeignKey("da_core.inquiries.id"), nullable=True),
    Column(
        "partner_task_id", UUID(as_uuid=True), ForeignKey("da_core.partner_tasks.id"), nullable=True
    ),
    Column("object_id", UUID(as_uuid=True), nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("kind", String(64), nullable=False),
    Column("audience", String(16), nullable=False),
    Column("partner_id", UUID(as_uuid=True), nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("correlation_id", UUID(as_uuid=True), nullable=False),
    Column("attempts", BigInteger, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("delivered_at", DateTime(timezone=True), nullable=True),
    Column("target_snapshot", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("audience IN ('internal','client','partner')", name="notification_audience"),
    CheckConstraint(
        "(audience='partner') = (partner_id IS NOT NULL)", name="notification_partner_scope"
    ),
    CheckConstraint("attempts>=0", name="notification_attempts"),
    Index(
        "notification_pending_idx",
        "next_attempt_at",
        "event_id",
        postgresql_where=text("delivered_at IS NULL"),
    ),
)
