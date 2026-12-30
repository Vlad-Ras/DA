"""Small bounded in-process worker; no external notification channels or fake identities."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.notification_events import emit_order_overdue, emit_partner_overdue, emit_stage_overdue
from da_core.order_models import orders
from da_core.partner_models import partner_tasks
from da_core.production_models import order_stages
from da_core.workspace_service import NotificationService

log = logging.getLogger(__name__)
Cursor = tuple[UUID, UUID]


async def scan_overdue(
    engine: AsyncEngine,
    timezone: ZoneInfo,
    previous: Cursor | None,
    *,
    batch: int = 20,
    partner: bool = False,
) -> Cursor | None:
    now = datetime.now(UTC)
    today = now.astimezone(timezone).date()
    table = partner_tasks if partner else order_stages
    conditions = [
        orders.c.deleted_at.is_(None),
        orders.c.archived_at.is_(None),
        orders.c.state.not_in(("delivered", "cancelled")),
        or_(
            and_(table.c.deadline_at.is_not(None), table.c.deadline_at < now),
            and_(table.c.deadline_date.is_not(None), table.c.deadline_date < today),
        ),
    ]
    if partner:
        conditions.append(table.c.state.in_(("assigned", "accepted", "rework")))
    else:
        conditions.extend(
            [
                table.c.retired_at.is_(None),
                table.c.assignee_id.is_not(None),
                table.c.state.not_in(("completed", "skipped")),
            ]
        )
    if previous:
        conditions.append(tuple_(table.c.order_id, table.c.id) > previous)
    async with engine.connect() as conn:
        stages = (
            await conn.execute(
                select(table.c.order_id, table.c.id)
                .join(orders, orders.c.id == table.c.order_id)
                .where(*conditions)
                .order_by(table.c.order_id, table.c.id)
                .limit(batch)
            )
        ).all()
    for order_id, subject_id in stages:
        async with engine.begin() as conn:
            if partner:
                await emit_partner_overdue(conn, order_id, subject_id, now, timezone)
            else:
                await emit_stage_overdue(conn, order_id, subject_id, now, timezone)
    if len(stages) < batch:
        return None
    return stages[-1][0], stages[-1][1]


async def scan_order_overdue(
    engine: AsyncEngine, timezone: ZoneInfo, previous: UUID | None, *, batch: int = 20
) -> UUID | None:
    now = datetime.now(UTC)
    today = now.astimezone(timezone).date()
    conditions = [
        orders.c.deleted_at.is_(None),
        orders.c.archived_at.is_(None),
        orders.c.state.not_in(("completed", "delivered", "cancelled")),
        or_(
            and_(orders.c.deadline_at.is_not(None), orders.c.deadline_at < now),
            and_(orders.c.deadline_date.is_not(None), orders.c.deadline_date < today),
        ),
    ]
    if previous:
        conditions.append(orders.c.id > previous)
    async with engine.connect() as conn:
        ids = (
            await conn.scalars(
                select(orders.c.id).where(*conditions).order_by(orders.c.id).limit(batch)
            )
        ).all()
    for order_id in ids:
        async with engine.begin() as conn:
            await emit_order_overdue(conn, order_id, now, timezone)
    return ids[-1] if len(ids) == batch else None


async def run_notifications(engine: AsyncEngine, timezone: ZoneInfo) -> None:
    """Delivery and overdue scans retry after failure; transaction commits are atomic."""
    service = NotificationService(engine, lambda: datetime.now(UTC))
    loop = asyncio.get_running_loop()
    deadline_scan = 0.0
    cursor = None
    partner_cursor = None
    order_cursor = None
    while True:
        try:
            if loop.time() >= deadline_scan:
                cursor = await scan_overdue(engine, timezone, cursor)
                partner_cursor = await scan_overdue(engine, timezone, partner_cursor, partner=True)
                order_cursor = await scan_order_overdue(engine, timezone, order_cursor)
                deadline_scan = loop.time() + (
                    5 if cursor or partner_cursor or order_cursor else 60
                )
            delivered = await service.deliver(batch=50)
            await asyncio.sleep(0.5 if delivered == 50 else 3)
        except (SQLAlchemyError, OSError, TimeoutError):
            # Never log parameters or personal details; the retained outbox permits recovery.
            log.warning("Notification delivery temporarily unavailable")
            await asyncio.sleep(10)
        except Exception as failure:
            # Keep durable worker alive after unexpected implementation failures,
            # but make the defect visible without leaking exception payloads.
            log.error("Notification worker failed (%s)", type(failure).__name__)
            await asyncio.sleep(10)
