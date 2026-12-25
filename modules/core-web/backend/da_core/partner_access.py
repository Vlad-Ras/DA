"""One exact task authorization predicate, independent of HTTP and storage."""

from typing import Any
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import ColumnElement

from da_core.errors import not_found
from da_core.order_models import participants
from da_core.orders_domain import Actor
from da_core.partner_models import partner_tasks


def task_clause(order_id: Any, partner_id: Any, task_id: Any = None) -> ColumnElement[bool]:
    conditions: list[ColumnElement[bool]] = [
        partner_tasks.c.order_id == order_id,
        partner_tasks.c.partner_id == partner_id,
        partner_tasks.c.state != "withdrawn",
        exists(
            select(participants.c.user_id).where(
                participants.c.order_id == partner_tasks.c.order_id,
                participants.c.user_id == partner_tasks.c.partner_id,
                participants.c.kind == "partner",
            )
        ),
    ]
    if task_id is not None:
        conditions.append(partner_tasks.c.id == task_id)
    return exists(select(partner_tasks.c.id).where(*conditions))


async def task_grant(
    conn: AsyncConnection, actor: Actor, order_id: UUID, task_id: UUID | None
) -> bool:
    if (
        actor.kind != "partner"
        or task_id is None
        or "orders.partner_tasks.read" not in actor.permissions
    ):
        return False
    return bool(await conn.scalar(select(task_clause(order_id, actor.id, task_id))))


async def validate_target(
    conn: AsyncConnection,
    order_id: UUID,
    partner_id: UUID,
    task_id: UUID | None,
    stage_id: UUID | None,
) -> None:
    if task_id is None:
        raise not_found()
    row = (
        await conn.execute(
            select(partner_tasks.c.stage_id).where(
                partner_tasks.c.id == task_id,
                partner_tasks.c.order_id == order_id,
                partner_tasks.c.partner_id == partner_id,
                partner_tasks.c.state != "withdrawn",
                task_clause(order_id, partner_id, task_id),
            )
        )
    ).one_or_none()
    if row is None or (stage_id is not None and row.stage_id != stage_id):
        raise not_found()
