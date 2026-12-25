"""Capture notification recipients atomically with a business event."""

from collections.abc import Iterable
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from da_core.material_models import notification_outbox
from da_core.materials_domain import Audience
from da_core.order_models import orders, participants
from da_core.partner_access import task_clause
from da_core.partner_models import partner_tasks
from da_core.production_models import order_stages
from da_core.workspace_domain import deadline_overdue
from da_core.workspace_models import notification_targets


async def recipients(conn: AsyncConnection, order_id: UUID, audience: Audience) -> set[UUID]:
    if audience == "partner":
        # Partner order membership alone must never expose an unassigned task.
        return set()
    kind = "employee" if audience == "internal" else "client"
    result = set(
        (
            await conn.scalars(
                select(participants.c.user_id).where(
                    participants.c.order_id == order_id,
                    participants.c.kind == kind,
                )
            )
        ).all()
    )
    if audience == "internal":
        owner = await conn.scalar(select(orders.c.created_by).where(orders.c.id == order_id))
        if owner is not None:
            result.add(owner)
    return result


async def enqueue(
    conn: AsyncConnection,
    *,
    order_id: UUID,
    object_id: UUID,
    actor_id: UUID,
    kind: str,
    audience: Audience,
    partner_id: UUID | None,
    occurred_at: datetime,
    correlation_id: UUID,
    targets: Iterable[UUID] | None = None,
    event_id: UUID | None = None,
    partner_task_id: UUID | None = None,
) -> UUID:
    if audience == "partner":
        selected: set[UUID] = set()
        if (
            partner_id is not None
            and partner_task_id is not None
            and await conn.scalar(select(task_clause(order_id, partner_id, partner_task_id)))
            and (targets is None or partner_id in set(targets))
        ):
            selected.add(partner_id)
    else:
        permitted = await recipients(conn, order_id, audience)
        selected = permitted if targets is None else permitted.intersection(targets)
    selected.discard(actor_id)
    event_id = event_id or uuid4()
    inserted = await conn.scalar(
        pg_insert(notification_outbox)
        .values(
            event_id=event_id,
            order_id=order_id,
            object_id=object_id,
            actor_id=actor_id,
            kind=kind,
            audience=audience,
            partner_id=partner_id,
            partner_task_id=partner_task_id,
            occurred_at=occurred_at,
            correlation_id=correlation_id,
            target_snapshot=False,
        )
        .on_conflict_do_nothing()
        .returning(notification_outbox.c.event_id)
    )
    # The same event must not grant newly eligible recipients access retrospectively.
    if inserted is None:
        return event_id
    if selected:
        await conn.execute(
            insert(notification_targets),
            [{"event_id": event_id, "user_id": recipient} for recipient in sorted(selected)],
        )
    await conn.execute(
        update(notification_outbox)
        .where(
            notification_outbox.c.event_id == event_id,
        )
        .values(target_snapshot=True)
    )
    return event_id


async def emit_stage_overdue(
    conn: AsyncConnection, order_id: UUID, stage_id: UUID, now: datetime, timezone: ZoneInfo
) -> UUID | None:
    """One idempotent deadline check, to be called by the bounded scheduler."""
    order = (
        (
            await conn.execute(
                select(orders)
                .where(
                    orders.c.id == order_id,
                    orders.c.deleted_at.is_(None),
                    orders.c.archived_at.is_(None),
                )
                .with_for_update(skip_locked=True)
            )
        )
        .mappings()
        .one_or_none()
    )
    if order is None or order["state"] in ("cancelled", "delivered"):
        return None
    stage = (
        (
            await conn.execute(
                select(order_stages)
                .where(
                    order_stages.c.order_id == order_id,
                    order_stages.c.id == stage_id,
                    order_stages.c.retired_at.is_(None),
                )
                .with_for_update(skip_locked=True)
            )
        )
        .mappings()
        .one_or_none()
    )
    if (
        stage is None
        or stage["state"] in ("completed", "skipped")
        or stage["assignee_id"] is None
        or not deadline_overdue(now, timezone, stage["deadline_at"], stage["deadline_date"])
    ):
        return None
    deadline = (
        stage["deadline_at"].isoformat()
        if stage["deadline_at"]
        else stage["deadline_date"].isoformat()
    )
    event_id = uuid5(NAMESPACE_URL, f"da:overdue:{stage_id}:{stage['assignee_id']}:{deadline}")
    system_actor = uuid5(NAMESPACE_URL, "da:system:deadline-monitor")
    return await enqueue(
        conn,
        order_id=order_id,
        object_id=stage_id,
        actor_id=system_actor,
        kind="stage.overdue",
        audience="internal",
        partner_id=None,
        occurred_at=now,
        correlation_id=event_id,
        targets={stage["assignee_id"]},
        event_id=event_id,
    )


async def emit_partner_overdue(
    conn: AsyncConnection,
    order_id: UUID,
    task_id: UUID,
    now: datetime,
    timezone: ZoneInfo,
) -> UUID | None:
    order = await conn.scalar(
        select(orders.c.id)
        .where(
            orders.c.id == order_id,
            orders.c.archived_at.is_(None),
            orders.c.deleted_at.is_(None),
            orders.c.state.not_in(("delivered", "cancelled")),
        )
        .with_for_update(skip_locked=True)
    )
    if order is None:
        return None
    task = (
        (
            await conn.execute(
                select(partner_tasks)
                .where(
                    partner_tasks.c.id == task_id,
                    partner_tasks.c.order_id == order_id,
                    partner_tasks.c.state.in_(("assigned", "accepted", "rework")),
                )
                .with_for_update(skip_locked=True)
            )
        )
        .mappings()
        .one_or_none()
    )
    if task is None or not deadline_overdue(
        now, timezone, task["deadline_at"], task["deadline_date"]
    ):
        return None
    if not await conn.scalar(select(task_clause(order_id, task["partner_id"], task_id))):
        return None
    due = (
        task["deadline_at"].isoformat()
        if task["deadline_at"]
        else task["deadline_date"].isoformat()
    )
    event_id = uuid5(NAMESPACE_URL, f"da:partner-overdue:{task_id}:{due}")
    actor_id = uuid5(NAMESPACE_URL, "da:system:deadline-monitor")
    await enqueue(
        conn,
        order_id=order_id,
        object_id=task_id,
        actor_id=actor_id,
        kind="partner_task.overdue",
        audience="partner",
        partner_id=task["partner_id"],
        partner_task_id=task_id,
        occurred_at=now,
        correlation_id=event_id,
        event_id=event_id,
    )
    await enqueue(
        conn,
        order_id=order_id,
        object_id=task_id,
        actor_id=actor_id,
        kind="partner_task.overdue",
        audience="internal",
        partner_id=None,
        partner_task_id=task_id,
        occurred_at=now,
        correlation_id=event_id,
        event_id=uuid5(NAMESPACE_URL, f"{event_id}:staff"),
    )
    return event_id


async def emit_order_overdue(
    conn: AsyncConnection, order_id: UUID, now: datetime, timezone: ZoneInfo
) -> UUID | None:
    order = (
        (
            await conn.execute(
                select(orders)
                .where(
                    orders.c.id == order_id,
                    orders.c.archived_at.is_(None),
                    orders.c.deleted_at.is_(None),
                    orders.c.state.not_in(("completed", "delivered", "cancelled")),
                )
                .with_for_update(skip_locked=True)
            )
        )
        .mappings()
        .one_or_none()
    )
    if order is None or not deadline_overdue(
        now, timezone, order["deadline_at"], order["deadline_date"]
    ):
        return None
    due = (
        order["deadline_at"].isoformat()
        if order["deadline_at"]
        else order["deadline_date"].isoformat()
    )
    event_id = uuid5(NAMESPACE_URL, f"da:order-overdue:{order_id}:{due}")
    actor_id = uuid5(NAMESPACE_URL, "da:system:deadline-monitor")
    for audience in ("internal", "client"):
        # Capture per recipient so a newly assigned responsible person also
        # receives a deadline notice on the next scan. Retries never duplicate.
        for recipient in sorted(await recipients(conn, order_id, audience)):
            await enqueue(
                conn,
                order_id=order_id,
                object_id=order_id,
                actor_id=actor_id,
                kind="order.overdue",
                audience=audience,
                partner_id=None,
                occurred_at=now,
                correlation_id=event_id,
                event_id=uuid5(NAMESPACE_URL, f"{event_id}:{audience}:{recipient}"),
                targets={recipient},
            )
    return event_id
