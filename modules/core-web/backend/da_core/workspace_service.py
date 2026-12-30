"""Transactional private preferences and durable permission-filtered inbox."""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import and_, exists, false, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.elements import ColumnElement

from da_core.errors import ApiFailure, etag_check, not_found
from da_core.inquiry_models import inquiries
from da_core.inquiry_service import inquiry_scope, select_inquiry
from da_core.material_models import document_links, notification_outbox, order_comments
from da_core.materials_domain import Audience
from da_core.order_models import orders
from da_core.order_service import find, scope
from da_core.orders_domain import Actor, invalid
from da_core.partner_access import task_clause
from da_core.partner_models import partner_tasks
from da_core.production_models import order_stages
from da_core.workspace_domain import WorkspacePreferences, audience_allowed
from da_core.workspace_models import notification_inbox, notification_targets, user_preferences


class PreferencesSnapshot(BaseModel):
    revision: int
    data: WorkspacePreferences

    @property
    def tag(self) -> str:
        # Preferences are addressed exclusively by the authenticated subject.
        return f'"preferences:{self.revision}"'


class PreferencesService:
    def __init__(self, engine: AsyncEngine, clock: Callable[[], datetime]) -> None:
        self.engine = engine
        self.clock = clock

    async def get(self, actor: Actor) -> PreferencesSnapshot:
        actor.require("workspace.preferences.read")
        async with self.engine.connect() as conn:
            row = (
                (
                    await conn.execute(
                        select(user_preferences).where(user_preferences.c.user_id == actor.id)
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return PreferencesSnapshot(revision=0, data=WorkspacePreferences())
        return PreferencesSnapshot(
            revision=row["revision"], data=WorkspacePreferences.model_validate(row["data"])
        )

    async def put(
        self,
        actor: Actor,
        data: WorkspacePreferences,
        if_match: str | None,
    ) -> PreferencesSnapshot:
        actor.require("workspace.preferences.write")
        actor.require("workspace.preferences.read")
        async with self.engine.begin() as conn:
            # One row per verified actor. Concurrent first writes serialize on the unique key.
            if if_match == '"preferences:0"':
                created = await conn.scalar(
                    pg_insert(user_preferences)
                    .values(
                        user_id=actor.id,
                        revision=1,
                        data=data.model_dump(mode="json"),
                        updated_at=self.clock(),
                    )
                    .on_conflict_do_nothing()
                    .returning(user_preferences.c.user_id)
                )
                if created is not None:
                    return PreferencesSnapshot(revision=1, data=data)
            row = (
                (
                    await conn.execute(
                        select(user_preferences)
                        .where(
                            user_preferences.c.user_id == actor.id,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                etag_check(if_match, '"preferences:0"')
                # Only first writer can insert; no row and correct tag is handled above.
                raise ApiFailure(409, "PREFERENCES_CONFLICT", "Настройки изменились")
            # A zero tag may replay only its own identical first write, never overwrite a winner.
            if (
                if_match == '"preferences:0"'
                and row["revision"] == 1
                and row["data"] == data.model_dump(mode="json")
            ):
                return PreferencesSnapshot(revision=1, data=data)
            etag_check(if_match, f'"preferences:{row["revision"]}"')
            new = row["revision"] + 1
            await conn.execute(
                update(user_preferences)
                .where(
                    user_preferences.c.user_id == actor.id,
                )
                .values(revision=new, data=data.model_dump(mode="json"), updated_at=self.clock())
            )
            return PreferencesSnapshot(revision=new, data=data)


def inbox_scope(actor: Actor) -> ColumnElement[bool]:
    """Apply current subject and source rights before pagination and counts."""
    audience: Audience = (
        "internal" if actor.internal else "partner" if actor.kind == "partner" else "client"
    )
    kinds: list[ColumnElement[bool]] = []
    comment_access: ColumnElement[bool]
    doc_access: ColumnElement[bool]
    order_kinds = [
        kind
        for kind in ("order.assignment.update", "order.deadline.update", "order.overdue")
        if audience_allowed(actor, audience, kind)
    ]
    if order_kinds:
        kinds.append(
            and_(
                notification_outbox.c.kind.in_(order_kinds),
                notification_outbox.c.object_id == notification_outbox.c.order_id,
                notification_outbox.c.partner_task_id.is_(None),
            )
        )
    if audience_allowed(actor, audience, "comment.create"):
        if actor.internal:
            comment_access = order_comments.c.audience.in_(("internal", "client", "partner"))
        elif actor.kind == "partner":
            comment_access = and_(
                order_comments.c.audience == "partner",
                order_comments.c.partner_id == actor.id,
                order_comments.c.partner_task_id == notification_outbox.c.partner_task_id,
            )
        else:
            comment_access = order_comments.c.audience == "client"
        kinds.append(
            and_(
                notification_outbox.c.kind.in_(
                    ("comment.create", "comment.edit", "comment.delete")
                ),
                exists(
                    select(order_comments.c.id).where(
                        order_comments.c.id == notification_outbox.c.object_id,
                        order_comments.c.order_id == notification_outbox.c.order_id,
                        comment_access,
                    )
                ),
            )
        )
    if audience_allowed(actor, audience, "document.approval"):
        if actor.internal:
            doc_access = document_links.c.visible_internal.is_(True)
        elif actor.kind == "partner":
            doc_access = and_(
                document_links.c.partner_id == actor.id,
                document_links.c.partner_task_id == notification_outbox.c.partner_task_id,
            )
        else:
            doc_access = document_links.c.visible_client.is_(True)
        kinds.append(
            and_(
                notification_outbox.c.kind.in_(
                    ("document.approval", "document.confirm", "document.retire")
                ),
                exists(
                    select(document_links.c.id).where(
                        document_links.c.id == notification_outbox.c.object_id,
                        document_links.c.order_id == notification_outbox.c.order_id,
                        document_links.c.state.in_(
                            ("active", "retired") if actor.internal else ("active",)
                        ),
                        doc_access,
                    )
                ),
            )
        )
    if audience_allowed(actor, audience, "stage.assign"):
        kinds.append(
            and_(
                notification_outbox.c.kind.in_(
                    ("stage.assign", "stage.deadline.update", "stage.overdue")
                ),
                exists(
                    select(order_stages.c.id).where(
                        order_stages.c.id == notification_outbox.c.object_id,
                        order_stages.c.order_id == notification_outbox.c.order_id,
                        order_stages.c.retired_at.is_(None),
                        order_stages.c.assignee_id == actor.id,
                    )
                ),
            )
        )
    if audience_allowed(actor, audience, "partner_task.assign"):
        kinds.append(
            and_(
                notification_outbox.c.kind.in_(
                    (
                        "partner_task.assign",
                        "partner_task.accept",
                        "partner_task.decline",
                        "partner_task.submit",
                        "partner_task.review.complete",
                        "partner_task.review.rework",
                        "partner_task.deadline.update",
                        "partner_task.update",
                        "partner_task.overdue",
                    )
                ),
                exists(
                    select(partner_tasks.c.id).where(
                        partner_tasks.c.id == notification_outbox.c.object_id,
                        partner_tasks.c.order_id == notification_outbox.c.order_id,
                    )
                ),
            )
        )
    order_scope = and_(
        notification_outbox.c.order_id.is_not(None),
        orders.c.deleted_at.is_(None),
        scope(actor),
        or_(*kinds) if kinds else false(),
    )
    if actor.kind == "partner":
        order_scope = and_(
            order_scope,
            notification_outbox.c.partner_task_id.is_not(None),
            task_clause(
                notification_outbox.c.order_id, actor.id, notification_outbox.c.partner_task_id
            ),
        )
    inquiry_access: ColumnElement[bool] = false()
    if audience_allowed(actor, audience, "inquiry.accept"):
        inquiry_access = and_(
            notification_outbox.c.inquiry_id.is_not(None),
            notification_outbox.c.object_id == inquiries.c.id,
            notification_outbox.c.kind.in_(
                (
                    "inquiry.create",
                    "inquiry.accept",
                    "inquiry.reject",
                    "inquiry.clarify",
                    "inquiry.reply",
                    "inquiry.link",
                )
            ),
            inquiry_scope(actor),
        )
    return and_(
        notification_inbox.c.user_id == actor.id,
        notification_outbox.c.audience == audience,
        or_(order_scope, inquiry_access),
    )


def inbox_query(actor: Actor, *, unread: bool) -> tuple[Any, list[Any]]:
    source = (
        notification_inbox.join(
            notification_outbox, notification_outbox.c.event_id == notification_inbox.c.event_id
        )
        .outerjoin(orders, orders.c.id == notification_outbox.c.order_id)
        .outerjoin(inquiries, inquiries.c.id == notification_outbox.c.inquiry_id)
    )
    conditions = [inbox_scope(actor)]
    if unread:
        conditions.append(notification_inbox.c.read_at.is_(None))
    return source, conditions


class NotificationService:
    def __init__(self, engine: AsyncEngine, clock: Callable[[], datetime]) -> None:
        self.engine = engine
        self.clock = clock

    async def deliver(self, batch: int = 100) -> int:
        """Internal worker: inbox rows and delivered marker commit together."""
        if not 1 <= batch <= 100:
            raise invalid("Размер пакета")
        now = self.clock()
        async with self.engine.begin() as conn:
            events = list(
                (
                    await conn.scalars(
                        select(notification_outbox.c.event_id)
                        .where(
                            notification_outbox.c.target_snapshot.is_(True),
                            notification_outbox.c.delivered_at.is_(None),
                            notification_outbox.c.next_attempt_at <= now,
                        )
                        .order_by(
                            notification_outbox.c.next_attempt_at, notification_outbox.c.event_id
                        )
                        .limit(batch)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            if not events:
                return 0
            await conn.execute(
                pg_insert(notification_inbox)
                .from_select(
                    ["event_id", "user_id"],
                    select(notification_targets.c.event_id, notification_targets.c.user_id).where(
                        notification_targets.c.event_id.in_(events)
                    ),
                )
                .on_conflict_do_nothing()
            )
            await conn.execute(
                update(notification_outbox)
                .where(
                    notification_outbox.c.event_id.in_(events),
                )
                .values(delivered_at=now)
            )
            return len(events)

    async def list_notifications(
        self, actor: Actor, page: int, size: int, *, unread: bool = False
    ) -> dict[str, Any]:
        actor.require("notifications.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                source, conditions = inbox_query(actor, unread=unread)
                total = await conn.scalar(
                    select(func.count()).select_from(source).where(*conditions)
                )
                rows = (
                    await conn.execute(
                        select(
                            notification_outbox.c.event_id,
                            notification_outbox.c.order_id,
                            notification_outbox.c.inquiry_id,
                            notification_outbox.c.partner_task_id,
                            notification_outbox.c.object_id,
                            notification_outbox.c.kind,
                            notification_outbox.c.occurred_at,
                            notification_inbox.c.read_at,
                        )
                        .select_from(source)
                        .where(*conditions)
                        .order_by(
                            notification_outbox.c.occurred_at.desc(),
                            notification_outbox.c.event_id.desc(),
                        )
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                ).mappings()
                return {
                    "data": [
                        {
                            "id": str(r["event_id"]),
                            "orderId": str(r["order_id"]) if r["order_id"] else None,
                            "inquiryId": str(r["inquiry_id"]) if r["inquiry_id"] else None,
                            "partnerTaskId": str(r["partner_task_id"])
                            if r["partner_task_id"]
                            else None,
                            "objectId": str(r["object_id"]),
                            "kind": r["kind"],
                            "createdAt": r["occurred_at"].isoformat(),
                            "read": r["read_at"] is not None,
                        }
                        for r in rows
                    ],
                    "totalItems": total,
                    "page": page,
                    "pageSize": size,
                }

    async def mark_read(self, actor: Actor, event_id: UUID, *, read: bool) -> None:
        actor.require("notifications.read")
        actor.require("notifications.write")
        async with self.engine.begin() as conn:
            source, conditions = inbox_query(actor, unread=False)
            subject = (
                await conn.execute(
                    select(notification_outbox.c.order_id, notification_outbox.c.inquiry_id)
                    .select_from(source)
                    .where(*conditions, notification_outbox.c.event_id == event_id)
                )
            ).one_or_none()
            if subject is None:
                raise not_found()
            if subject.order_id:
                await find(conn, actor, subject.order_id, lock=True)
            elif subject.inquiry_id:
                await select_inquiry(conn, actor, subject.inquiry_id, lock=True)
            else:
                raise not_found()
            visible = await conn.scalar(
                select(notification_inbox.c.event_id)
                .select_from(source)
                .where(*conditions, notification_outbox.c.event_id == event_id)
            )
            if visible is None:
                raise not_found()
            await conn.execute(
                update(notification_inbox)
                .where(
                    notification_inbox.c.event_id == event_id,
                    notification_inbox.c.user_id == actor.id,
                )
                .values(
                    read_at=func.coalesce(notification_inbox.c.read_at, self.clock())
                    if read
                    else None
                )
            )
