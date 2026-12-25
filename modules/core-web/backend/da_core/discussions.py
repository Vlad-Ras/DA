"""Transactional order discussions. External partner task grants arrive in M6."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from da_core.errors import ApiFailure, etag_check, forbidden, not_found
from da_core.idempotency import Reservation, reserve
from da_core.material_models import (
    comment_attachments,
    comment_history,
    document_links,
    order_comments,
)
from da_core.materials_domain import (
    Audience,
    DiscussionScope,
    DocumentVisibility,
    attachment_visible,
    can_see_discussion,
    can_see_document,
)
from da_core.models import idempotency, outbox
from da_core.notification_events import enqueue
from da_core.order_service import find
from da_core.orders_domain import Actor, invalid
from da_core.partner_access import task_grant, validate_target
from da_core.production_models import order_stages

CommentBody = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=10000, pattern=r"\S")
]


class CommentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: DiscussionScope
    text: CommentBody
    attachment_ids: Annotated[list[UUID], Field(max_length=100)] = Field(default_factory=list)


class CommentSnapshot(BaseModel):
    id: UUID
    order_id: UUID
    stage_id: UUID | None
    author_id: UUID
    audience: Audience
    partner_id: UUID | None
    partner_task_id: UUID | None = None
    text: CommentBody
    attachment_ids: list[UUID]
    revision: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None

    @property
    def tag(self) -> str:
        return f'"{self.id}:{self.revision}"'

    @property
    def scope(self) -> DiscussionScope:
        return DiscussionScope(
            audience=self.audience,
            partner_id=self.partner_id,
            partner_task_id=self.partner_task_id,
            stage_id=self.stage_id,
        )

    def projection(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "authorId": str(self.author_id),
            "text": self.text,
            "visibility": "internal" if self.audience == "internal" else "external",
            "audience": self.audience,
            "partnerId": str(self.partner_id) if self.partner_id else None,
            "stageId": str(self.stage_id) if self.stage_id else None,
            **({"partnerTaskId": str(self.partner_task_id)} if self.partner_task_id else {}),
            "attachmentLinkIds": [str(i) for i in self.attachment_ids],
            "createdAt": self.created_at.isoformat().replace("+00:00", "Z"),
            "updatedAt": self.updated_at.isoformat().replace("+00:00", "Z"),
            "revision": self.revision,
        }


def visibility_from_row(row: Any) -> DocumentVisibility:
    audiences: set[Audience] = set()
    if row["visible_internal"]:
        audiences.add("internal")
    if row["visible_client"]:
        audiences.add("client")
    if row["partner_id"] is not None:
        audiences.add("partner")
    return DocumentVisibility(
        audiences=frozenset(audiences),
        partner_id=row["partner_id"],
        partner_task_id=row["partner_task_id"],
    )


async def select_scope(
    conn: AsyncConnection, actor: Actor, order_id: UUID, scope: DiscussionScope, *, writing: bool
) -> None:
    grant = await task_grant(conn, actor, order_id, scope.partner_task_id)
    if not can_see_discussion(actor, scope, partner_task_access=grant):
        raise forbidden()
    if writing and scope.partner_id is not None:
        await validate_target(
            conn, order_id, scope.partner_id, scope.partner_task_id, scope.stage_id
        )
    if scope.stage_id is not None and writing:
        stage = await conn.scalar(
            select(order_stages.c.id).where(
                order_stages.c.order_id == order_id,
                order_stages.c.id == scope.stage_id,
                order_stages.c.retired_at.is_(None),
            )
        )
        if stage is None:
            raise not_found()
        if actor.kind == "client":
            # An external caller cannot probe the UUID of an internal stage.
            permitted = await conn.scalar(
                select(
                    exists(
                        select(order_comments.c.id).where(
                            order_comments.c.order_id == order_id,
                            order_comments.c.stage_id == scope.stage_id,
                            order_comments.c.audience == "client",
                            order_comments.c.deleted_at.is_(None),
                        )
                    )
                    | exists(
                        select(document_links.c.id).where(
                            document_links.c.order_id == order_id,
                            document_links.c.stage_id == scope.stage_id,
                            document_links.c.state == "active",
                            document_links.c.visible_client.is_(True),
                        )
                    )
                )
            )
            if not permitted:
                raise not_found()


async def load_comments(
    conn: AsyncConnection, rows: Sequence[Any], actor: Actor, *, filter_attachments: bool = True
) -> list[CommentSnapshot]:
    ids = [row["id"] for row in rows]
    if not ids:
        return []
    attachments: dict[UUID, list[UUID]] = defaultdict(list)
    grants: dict[UUID, bool] = {}
    by_id = {row["id"]: row for row in rows}
    for row in (
        await conn.execute(
            select(comment_attachments.c.comment_id, document_links)
            .join(document_links, document_links.c.id == comment_attachments.c.link_id)
            .where(comment_attachments.c.comment_id.in_(ids))
            .order_by(comment_attachments.c.link_id)
        )
    ).mappings():
        base = by_id[row["comment_id"]]
        scope = DiscussionScope(
            audience=base["audience"],
            partner_id=base["partner_id"],
            partner_task_id=base["partner_task_id"],
            stage_id=base["stage_id"],
        )
        grant = False
        if filter_attachments and actor.kind == "partner" and scope.partner_task_id is not None:
            if scope.partner_task_id not in grants:
                grants[scope.partner_task_id] = await task_grant(
                    conn, actor, base["order_id"], scope.partner_task_id
                )
            grant = grants[scope.partner_task_id]
        if (
            not filter_attachments
            or row["state"] == "active"
            and attachment_visible(visibility_from_row(row), scope)
            and "orders.documents.read" in actor.permissions
            and can_see_document(actor, visibility_from_row(row), partner_task_access=grant)
        ):
            attachments[row["comment_id"]].append(row["id"])
    return [
        CommentSnapshot.model_validate(
            {**row, "text": row["body"], "attachment_ids": attachments[row["id"]]}
        )
        for row in rows
    ]


async def current_attachment_projection(
    conn: AsyncConnection, actor: Actor, snapshot: CommentSnapshot
) -> CommentSnapshot:
    if not snapshot.attachment_ids:
        return snapshot
    if "orders.documents.read" not in actor.permissions:
        return snapshot.model_copy(update={"attachment_ids": []})
    rows = (
        await conn.execute(
            select(document_links).where(
                document_links.c.order_id == snapshot.order_id,
                document_links.c.id.in_(snapshot.attachment_ids),
                document_links.c.state == "active",
            )
        )
    ).mappings()
    grant = await task_grant(conn, actor, snapshot.order_id, snapshot.partner_task_id)
    visible = {
        row["id"]
        for row in rows
        if attachment_visible(visibility_from_row(row), snapshot.scope)
        and can_see_document(actor, visibility_from_row(row), partner_task_access=grant)
    }
    return snapshot.model_copy(
        update={"attachment_ids": [i for i in snapshot.attachment_ids if i in visible]}
    )


async def checked_attachments(
    conn: AsyncConnection,
    actor: Actor,
    order_id: UUID,
    scope: DiscussionScope,
    link_ids: Sequence[UUID],
) -> None:
    if len(link_ids) > 100 or len(set(link_ids)) != len(link_ids):
        raise invalid("Повтор вложения")
    if not link_ids:
        return
    actor.require("orders.documents.read")
    rows = (
        (
            await conn.execute(
                select(document_links).where(
                    document_links.c.order_id == order_id,
                    document_links.c.id.in_(link_ids),
                    document_links.c.state == "active",
                )
            )
        )
        .mappings()
        .all()
    )
    grant = await task_grant(conn, actor, order_id, scope.partner_task_id)
    if len(rows) != len(link_ids) or any(
        not attachment_visible(visibility_from_row(row), scope)
        or not can_see_document(actor, visibility_from_row(row), partner_task_access=grant)
        for row in rows
    ):
        raise invalid("Вложение не существует или недоступно всем участникам обсуждения")


async def write_attachments(
    conn: AsyncConnection, order_id: UUID, comment_id: UUID, ids: Sequence[UUID]
) -> None:
    await conn.execute(
        delete(comment_attachments).where(comment_attachments.c.comment_id == comment_id)
    )
    if ids:
        await conn.execute(
            insert(comment_attachments),
            [{"order_id": order_id, "comment_id": comment_id, "link_id": uid} for uid in ids],
        )


async def remember_comment(
    conn: AsyncConnection,
    actor: Actor,
    reservation: Reservation[CommentSnapshot],
    result: CommentSnapshot,
    previous: CommentSnapshot | None,
    action: str,
    correlation_id: UUID,
) -> None:
    snapshot = result.model_dump(mode="json")
    await conn.execute(
        insert(comment_history).values(
            id=uuid4(),
            comment_id=result.id,
            actor_id=actor.id,
            revision=result.revision,
            action=action,
            occurred_at=result.updated_at,
            correlation_id=correlation_id,
            before=previous.model_dump(mode="json") if previous else None,
            after=snapshot,
        )
    )
    await conn.execute(
        insert(outbox).values(
            event_id=uuid4(),
            actor_id=actor.id,
            object_id=result.id,
            object_type="comment",
            action=action,
            result="success",
            occurred_at=result.updated_at,
            correlation_id=correlation_id,
        )
    )
    await enqueue(
        conn,
        order_id=result.order_id,
        object_id=result.id,
        actor_id=actor.id,
        kind=action,
        audience=result.audience,
        partner_id=result.partner_id,
        partner_task_id=result.partner_task_id,
        occurred_at=result.updated_at,
        correlation_id=correlation_id,
    )
    if result.audience != "internal":
        # Internal staff with order access must also hear of external messages.
        await enqueue(
            conn,
            order_id=result.order_id,
            object_id=result.id,
            actor_id=actor.id,
            kind=action,
            audience="internal",
            partner_id=None,
            partner_task_id=result.partner_task_id,
            occurred_at=result.updated_at,
            correlation_id=correlation_id,
        )
    await conn.execute(
        insert(idempotency).values(
            actor_id=actor.id,
            operation=reservation.operation,
            key_hash=reservation.key_digest,
            request_hash=reservation.payload_digest,
            order_id=result.order_id,
            response=snapshot,
            etag=result.tag,
        )
    )


class DiscussionService:
    def __init__(self, engine: AsyncEngine, clock: Callable[[], datetime]) -> None:
        self.engine = engine
        self.clock = clock

    async def create(
        self, actor: Actor, order_id: UUID, draft: CommentDraft, key: str, correlation_id: UUID
    ) -> CommentSnapshot:
        actor.require("comments.write")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"POST /api/v1/orders/{order_id}/comments",
                key,
                draft.model_dump(mode="json"),
                CommentSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            await select_scope(conn, actor, order_id, draft.scope, writing=True)
            if reservation.prior is not None:
                row = (
                    (
                        await conn.execute(
                            select(order_comments).where(
                                order_comments.c.id == reservation.prior.id,
                                order_comments.c.order_id == order_id,
                                order_comments.c.deleted_at.is_(None),
                            )
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    raise not_found()
                return await current_attachment_projection(conn, actor, reservation.prior)
            if order["archived_at"] or order["blocked_at"]:
                raise ApiFailure(409, "ORDER_PROTECTED", "Заказ закрыт для изменений")
            await checked_attachments(conn, actor, order_id, draft.scope, draft.attachment_ids)
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        insert(order_comments)
                        .values(
                            id=uuid4(),
                            order_id=order_id,
                            stage_id=draft.scope.stage_id,
                            author_id=actor.id,
                            audience=draft.scope.audience,
                            partner_id=draft.scope.partner_id,
                            partner_task_id=draft.scope.partner_task_id,
                            body=draft.text,
                            created_at=now,
                            updated_at=now,
                        )
                        .returning(*order_comments.c)
                    )
                )
                .mappings()
                .one()
            )
            await write_attachments(conn, order_id, row["id"], draft.attachment_ids)
            result = (await load_comments(conn, [row], actor, filter_attachments=False))[0]
            await remember_comment(
                conn, actor, reservation, result, None, "comment.create", correlation_id
            )
            return await current_attachment_projection(conn, actor, result)

    async def list_comments(
        self,
        actor: Actor,
        order_id: UUID,
        page: int,
        page_size: int,
        stage_id: UUID | None = None,
        partner_task_id: UUID | None = None,
    ) -> dict[str, Any]:
        actor.require("comments.read")
        if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
            raise invalid("Некорректная страница")
        if (
            actor.internal
            and not actor.full_view
            or actor.kind == "partner"
            and partner_task_id is None
        ):
            raise forbidden()
        conditions = [order_comments.c.order_id == order_id, order_comments.c.deleted_at.is_(None)]
        if actor.kind == "client":
            if partner_task_id is not None:
                raise forbidden()
            conditions.append(order_comments.c.audience == "client")
        elif actor.kind == "partner":
            conditions.extend(
                [order_comments.c.audience == "partner", order_comments.c.partner_id == actor.id]
            )
        if partner_task_id is not None:
            conditions.append(order_comments.c.partner_task_id == partner_task_id)
        if stage_id is not None:
            conditions.append(order_comments.c.stage_id == stage_id)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await find(conn, actor, order_id)
                if actor.kind == "partner" and not await task_grant(
                    conn, actor, order_id, partner_task_id
                ):
                    raise not_found()
                count = await conn.scalar(
                    select(func.count()).select_from(order_comments).where(*conditions)
                )
                rows = (
                    (
                        await conn.execute(
                            select(order_comments)
                            .where(*conditions)
                            .order_by(order_comments.c.created_at, order_comments.c.id)
                            .offset((page - 1) * page_size)
                            .limit(page_size)
                        )
                    )
                    .mappings()
                    .all()
                )
                entries = await load_comments(conn, rows, actor)
        return {
            "data": [c.projection() for c in entries],
            "totalItems": count,
            "page": page,
            "pageSize": page_size,
        }

    async def mutate(
        self,
        actor: Actor,
        order_id: UUID,
        comment_id: UUID,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
        *,
        text: CommentBody | None = None,
        attachment_ids: list[UUID] | None = None,
        remove: bool = False,
    ) -> CommentSnapshot:
        actor.require("comments.write")
        if not remove and text is None and attachment_ids is None:
            raise invalid("Нет изменений")
        action = "comment.delete" if remove else "comment.edit"
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"{action}:{order_id}:{comment_id}",
                key,
                {
                    "text": text,
                    "attachment_ids": [str(i) for i in attachment_ids]
                    if attachment_ids is not None
                    else None,
                    "if_match": if_match,
                },
                CommentSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            row = (
                (
                    await conn.execute(
                        select(order_comments)
                        .where(
                            order_comments.c.id == comment_id, order_comments.c.order_id == order_id
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise not_found()
            previous = (await load_comments(conn, [row], actor, filter_attachments=False))[0]
            await select_scope(conn, actor, order_id, previous.scope, writing=False)
            if actor.id != previous.author_id:
                actor.require("comments.manage", internal=True)
            if reservation.prior is not None:
                if not remove and previous.deleted_at is not None:
                    raise not_found()
                return (
                    reservation.prior
                    if remove
                    else await current_attachment_projection(conn, actor, reservation.prior)
                )
            if previous.deleted_at:
                raise not_found()
            if order["archived_at"] or order["blocked_at"]:
                raise ApiFailure(409, "ORDER_PROTECTED", "Заказ закрыт для изменений")
            etag_check(if_match, previous.tag)
            now = self.clock()
            changes: dict[str, Any] = {"revision": previous.revision + 1, "updated_at": now}
            if remove:
                changes["deleted_at"] = now
            else:
                if text is not None:
                    # Reuse model validation at the service boundary.
                    validated = CommentDraft(scope=previous.scope, text=text)
                    changes["body"] = validated.text
                if attachment_ids is not None:
                    await checked_attachments(conn, actor, order_id, previous.scope, attachment_ids)
                    await write_attachments(conn, order_id, comment_id, attachment_ids)
            row = (
                (
                    await conn.execute(
                        update(order_comments)
                        .where(order_comments.c.id == comment_id)
                        .values(**changes)
                        .returning(*order_comments.c)
                    )
                )
                .mappings()
                .one()
            )
            result = (await load_comments(conn, [row], actor, filter_attachments=False))[0]
            await remember_comment(
                conn, actor, reservation, result, previous, action, correlation_id
            )
            return result if remove else (await load_comments(conn, [row], actor))[0]

    async def history(
        self, actor: Actor, order_id: UUID, comment_id: UUID, page: int, page_size: int
    ) -> dict[str, Any]:
        actor.require("comments.read")
        if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await find(conn, actor, order_id)
                row = (
                    (
                        await conn.execute(
                            select(order_comments).where(
                                order_comments.c.id == comment_id,
                                order_comments.c.order_id == order_id,
                            )
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    raise not_found()
                current = (await load_comments(conn, [row], actor, filter_attachments=False))[0]
                await select_scope(conn, actor, order_id, current.scope, writing=False)
                moderator = actor.internal and "comments.manage" in actor.permissions
                if current.deleted_at is not None and not moderator:
                    raise not_found()
                if actor.id != current.author_id and not moderator:
                    raise forbidden()
                total = await conn.scalar(
                    select(func.count())
                    .select_from(comment_history)
                    .where(comment_history.c.comment_id == comment_id)
                )
                entries = (
                    (
                        await conn.execute(
                            select(comment_history)
                            .where(comment_history.c.comment_id == comment_id)
                            .order_by(comment_history.c.revision.desc())
                            .offset((page - 1) * page_size)
                            .limit(page_size)
                        )
                    )
                    .mappings()
                    .all()
                )
                result = []
                for history in entries:
                    previous = (
                        CommentSnapshot.model_validate(history["before"])
                        if history["before"]
                        else None
                    )
                    after = CommentSnapshot.model_validate(history["after"])
                    result.append(
                        {
                            "id": str(history["id"]),
                            "actorId": str(history["actor_id"]),
                            "revision": history["revision"],
                            "action": history["action"],
                            "createdAt": history["occurred_at"].isoformat().replace("+00:00", "Z"),
                            "before": (
                                await current_attachment_projection(conn, actor, previous)
                            ).projection()
                            if previous
                            else None,
                            "after": (
                                await current_attachment_projection(conn, actor, after)
                            ).projection(),
                        }
                    )
        return {"data": result, "totalItems": total, "page": page, "pageSize": page_size}
