"""Authenticated pre-order inquiries and explicit verified-client order linkage."""

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import false, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import ColumnElement

from da_core.errors import etag_check, forbidden, not_found
from da_core.idempotency import Reservation, reserve
from da_core.inquiry_domain import (
    InquiryAction,
    InquiryDraft,
    InquirySnapshot,
    InquiryState,
    transition,
    visible,
)
from da_core.inquiry_models import inquiries, inquiry_history
from da_core.material_models import notification_outbox
from da_core.models import idempotency, outbox
from da_core.order_models import orders, participants
from da_core.order_service import find, scope
from da_core.orders_domain import Actor, invalid
from da_core.workspace_models import notification_targets


def inquiry_scope(actor: Actor) -> ColumnElement[bool]:
    if "inquiries.read" not in actor.permissions:
        return false()
    if actor.kind == "client":
        return inquiries.c.customer_id == actor.id
    if not actor.internal:
        return false()
    if "inquiries.manage_all" in actor.permissions:
        return inquiries.c.id.is_not(None)
    if "inquiries.triage" in actor.permissions:
        return or_(inquiries.c.assignee_id == actor.id, inquiries.c.assignee_id.is_(None))
    return inquiries.c.assignee_id == actor.id


async def select_inquiry(
    conn: AsyncConnection, actor: Actor, inquiry_id: UUID, *, lock: bool = False
) -> InquirySnapshot:
    query = select(inquiries).where(inquiries.c.id == inquiry_id, inquiry_scope(actor))
    if lock:
        query = query.with_for_update()
    row = (await conn.execute(query)).mappings().one_or_none()
    if row is None:
        raise not_found()
    result = InquirySnapshot.model_validate(row)
    if not visible(actor, result):
        raise not_found()
    return result


async def visible_orders(
    conn: AsyncConnection, actor: Actor, snapshots: Sequence[InquirySnapshot]
) -> set[UUID]:
    ids = {i.linked_order_id for i in snapshots if i.linked_order_id is not None}
    if not ids or "orders.read" not in actor.permissions:
        return set()
    return set(
        (
            await conn.scalars(
                select(orders.c.id).where(
                    orders.c.id.in_(ids),
                    orders.c.deleted_at.is_(None),
                    scope(actor),
                )
            )
        ).all()
    )


def project(actor: Actor, inquiry: InquirySnapshot, allowed_orders: set[UUID]) -> dict[str, Any]:
    result = {
        "id": str(inquiry.id),
        "title": inquiry.title,
        "text": inquiry.text,
        "state": inquiry.state,
        "revision": inquiry.revision,
        "linkedOrderId": str(inquiry.linked_order_id)
        if inquiry.linked_order_id in allowed_orders
        else None,
        "createdAt": inquiry.created_at.isoformat().replace("+00:00", "Z"),
        "updatedAt": inquiry.updated_at.isoformat().replace("+00:00", "Z"),
    }
    if actor.internal:
        result.update(
            {
                "customerId": str(inquiry.customer_id),
                "assigneeId": str(inquiry.assignee_id) if inquiry.assignee_id else None,
            }
        )
    return result


async def emit_notice(
    conn: AsyncConnection, actor: Actor, current: InquirySnapshot, action: str, correlation: UUID
) -> None:
    # No D directory enumeration: an unassigned new inquiry remains visible in
    # the triage queue. Once assigned, snapshot exactly that employee or client.
    recipients = []
    if actor.id != current.customer_id:
        recipients.append(("client", current.customer_id))
    if current.assignee_id and actor.id != current.assignee_id:
        recipients.append(("internal", current.assignee_id))
    for audience, recipient in recipients:
        event = uuid4()
        await conn.execute(
            insert(notification_outbox).values(
                event_id=event,
                inquiry_id=current.id,
                object_id=current.id,
                actor_id=actor.id,
                kind="inquiry." + action,
                audience=audience,
                occurred_at=current.updated_at,
                correlation_id=correlation,
                target_snapshot=False,
            )
        )
        await conn.execute(insert(notification_targets).values(event_id=event, user_id=recipient))
        await conn.execute(
            update(notification_outbox)
            .where(notification_outbox.c.event_id == event)
            .values(target_snapshot=True)
        )


async def remember(
    conn: AsyncConnection,
    actor: Actor,
    previous: InquirySnapshot | None,
    current: InquirySnapshot,
    reservation: Reservation[InquirySnapshot],
    action: str,
    text: str | None,
    correlation: UUID,
) -> None:
    await conn.execute(
        insert(inquiry_history).values(
            id=uuid4(),
            inquiry_id=current.id,
            revision=current.revision,
            actor_id=actor.id,
            actor_kind=actor.kind,
            action=action,
            text=text,
            before_state=previous.state if previous else None,
            after_state=current.state,
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    )
    await conn.execute(
        insert(outbox).values(
            event_id=uuid4(),
            actor_id=actor.id,
            object_id=current.id,
            object_type="inquiry",
            action="inquiry." + action,
            result="success",
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    )
    await conn.execute(
        insert(idempotency).values(
            actor_id=actor.id,
            operation=reservation.operation,
            key_hash=reservation.key_digest,
            request_hash=reservation.payload_digest,
            inquiry_id=current.id,
            response=current.model_dump(mode="json"),
            etag=current.tag,
        )
    )
    await emit_notice(conn, actor, current, action, correlation)


class InquiryService:
    def __init__(self, engine: AsyncEngine, clock: Callable[[], datetime]) -> None:
        self.engine = engine
        self.clock = clock

    async def create(
        self, actor: Actor, draft: InquiryDraft, key: str, correlation: UUID
    ) -> InquirySnapshot:
        actor.require("inquiries.read")
        actor.require("inquiries.write")
        if actor.kind != "client":
            raise forbidden()
        async with self.engine.begin() as conn:
            operation = await reserve(
                conn, actor, "inquiry:create", key, draft.model_dump(mode="json"), InquirySnapshot
            )
            if operation.prior is not None:
                await select_inquiry(conn, actor, operation.prior.id)
                return operation.prior
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        insert(inquiries)
                        .values(
                            id=uuid4(),
                            customer_id=actor.id,
                            title=draft.title,
                            text=draft.text,
                            state="new",
                            revision=1,
                            created_at=now,
                            updated_at=now,
                        )
                        .returning(*inquiries.c)
                    )
                )
                .mappings()
                .one()
            )
            result = InquirySnapshot.model_validate(row)
            await remember(conn, actor, None, result, operation, "create", draft.text, correlation)
            return result

    async def get(self, actor: Actor, inquiry_id: UUID) -> tuple[InquirySnapshot, dict[str, Any]]:
        actor.require("inquiries.read")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                item = await select_inquiry(conn, actor, inquiry_id)
                return item, project(actor, item, await visible_orders(conn, actor, [item]))

    async def list(
        self, actor: Actor, page: int, size: int, state: InquiryState | None = None
    ) -> dict[str, Any]:
        actor.require("inquiries.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise invalid("Некорректная страница")
        conditions = [inquiry_scope(actor)]
        if state is not None:
            conditions.append(inquiries.c.state == state)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                count = await conn.scalar(
                    select(func.count()).select_from(inquiries).where(*conditions)
                )
                rows = (
                    await conn.execute(
                        select(inquiries)
                        .where(*conditions)
                        .order_by(inquiries.c.created_at.desc(), inquiries.c.id.desc())
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                ).mappings()
                snapshots = [InquirySnapshot.model_validate(row) for row in rows]
                allowed = await visible_orders(conn, actor, snapshots)
                return {
                    "data": [project(actor, i, allowed) for i in snapshots],
                    "totalItems": count,
                    "page": page,
                    "pageSize": size,
                }

    async def command(
        self,
        actor: Actor,
        inquiry_id: UUID,
        action: InquiryAction,
        key: str,
        if_match: str | None,
        correlation: UUID,
        *,
        text: str | None = None,
        order_id: UUID | None = None,
    ) -> InquirySnapshot:
        actor.require("inquiries.read")
        # Repeat requests are checked against current role/scope before replay.
        if actor.internal:
            if not {"inquiries.triage", "inquiries.manage_all"}.intersection(actor.permissions):
                raise forbidden()
        else:
            actor.require("inquiries.write")
        async with self.engine.begin() as conn:
            await select_inquiry(conn, actor, inquiry_id)
            operation = await reserve(
                conn,
                actor,
                f"inquiry:{inquiry_id}:{action}",
                key,
                {
                    "text": text,
                    "order_id": str(order_id) if order_id else None,
                    "if_match": if_match,
                },
                InquirySnapshot,
            )
            current = await select_inquiry(conn, actor, inquiry_id, lock=True)
            if operation.prior is not None:
                return operation.prior
            etag_check(if_match, current.tag)
            state = transition(actor, current, action, text, order_id)
            if order_id is not None:
                actor.require("orders.read", internal=True)
                # Same verified customer must already be explicitly linked to this order.
                await find(conn, actor, order_id, lock=True)
                verified = await conn.scalar(
                    select(participants.c.user_id).where(
                        participants.c.order_id == order_id,
                        participants.c.user_id == current.customer_id,
                        participants.c.kind == "client",
                    )
                )
                if verified is None:
                    raise not_found()
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(inquiries)
                        .where(inquiries.c.id == inquiry_id)
                        .values(
                            state=state,
                            revision=current.revision + 1,
                            updated_at=now,
                            assignee_id=current.assignee_id or actor.id,
                            linked_order_id=order_id
                            if action == "link"
                            else current.linked_order_id,
                        )
                        .returning(*inquiries.c)
                    )
                )
                .mappings()
                .one()
            )
            result = InquirySnapshot.model_validate(row)
            await remember(conn, actor, current, result, operation, action, text, correlation)
            return result

    async def history(self, actor: Actor, inquiry_id: UUID, page: int, size: int) -> dict[str, Any]:
        actor.require("inquiries.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await select_inquiry(conn, actor, inquiry_id)
                conditions = [inquiry_history.c.inquiry_id == inquiry_id]
                count = await conn.scalar(
                    select(func.count()).select_from(inquiry_history).where(*conditions)
                )
                rows = (
                    await conn.execute(
                        select(inquiry_history)
                        .where(*conditions)
                        .order_by(inquiry_history.c.revision.desc())
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                ).mappings()
                return {
                    "data": [
                        {
                            "id": str(r["id"]),
                            "revision": r["revision"],
                            "action": r["action"],
                            "actorKind": r["actor_kind"],
                            "text": r["text"],
                            "state": r["after_state"],
                            "createdAt": r["occurred_at"].isoformat().replace("+00:00", "Z"),
                            **(
                                {"actorId": str(r["actor_id"])}
                                if actor.internal or actor.id == r["actor_id"]
                                else {}
                            ),
                        }
                        for r in rows
                    ],
                    "totalItems": count,
                    "page": page,
                    "pageSize": size,
                }
