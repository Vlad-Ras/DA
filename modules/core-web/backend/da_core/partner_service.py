"""Transactional partner workload; no public routes until the shared contract is agreed."""

import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import ColumnElement

from da_core.document_service import FileStoragePort, UnknownPinResult, snapshot
from da_core.errors import ApiFailure, etag_check, forbidden, not_found
from da_core.idempotency import Reservation, reserve
from da_core.material_models import document_links
from da_core.materials_domain import DocumentIntent, confirm_pin
from da_core.models import idempotency, outbox
from da_core.notification_events import enqueue
from da_core.order_models import orders, participants
from da_core.order_service import find, scope
from da_core.orders_domain import Actor, VerifiedParty, invalid
from da_core.partner_domain import (
    PartnerTaskDraft,
    PartnerTaskSnapshot,
    TaskAction,
    TaskState,
    task_visible,
    transition,
)
from da_core.partner_models import (
    partner_task_history,
    partner_task_results,
    partner_task_submissions,
    partner_tasks,
)
from da_core.production_models import order_stages


def manager(actor: Actor) -> None:
    actor.require("orders.partner_tasks.manage", internal=True)
    actor.require("orders.partner_tasks.read")
    if not actor.full_view:
        raise forbidden()


def projection(actor: Actor, task: PartnerTaskSnapshot) -> dict[str, Any]:
    value = {
        "id": str(task.id),
        "orderId": str(task.order_id),
        "title": task.title,
        "instructions": task.instructions,
        "requiresMaterial": task.requires_material,
        "state": task.state,
        "revision": task.revision,
        "deadline": task.deadline_at.isoformat().replace("+00:00", "Z")
        if task.deadline_at
        else None,
        "deadlineDate": task.deadline_date.isoformat() if task.deadline_date else None,
        "createdAt": task.created_at.isoformat().replace("+00:00", "Z"),
        "updatedAt": task.updated_at.isoformat().replace("+00:00", "Z"),
    }
    if actor.internal:
        value.update(
            {
                "partnerId": str(task.partner_id),
                "stageId": str(task.stage_id) if task.stage_id else None,
            }
        )
    return value


async def task_member(conn: AsyncConnection, order_id: UUID, partner_id: UUID) -> bool:
    return bool(
        await conn.scalar(
            select(
                exists(
                    select(participants.c.user_id).where(
                        participants.c.order_id == order_id,
                        participants.c.user_id == partner_id,
                        participants.c.kind == "partner",
                    )
                )
            )
        )
    )


async def select_task(
    conn: AsyncConnection, actor: Actor, order_id: UUID, task_id: UUID
) -> PartnerTaskSnapshot:
    row = (
        (
            await conn.execute(
                select(partner_tasks)
                .where(
                    partner_tasks.c.id == task_id,
                    partner_tasks.c.order_id == order_id,
                )
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise not_found()
    task = PartnerTaskSnapshot.model_validate(row)
    member = True if actor.internal else await task_member(conn, order_id, actor.id)
    if not task_visible(actor, task, member=member):
        raise not_found()
    return task


async def remember(
    conn: AsyncConnection,
    actor: Actor,
    previous: PartnerTaskSnapshot | None,
    current: PartnerTaskSnapshot,
    reservation: Reservation[PartnerTaskSnapshot],
    action: str,
    reason: str | None,
    correlation: UUID,
) -> None:
    data = current.model_dump(mode="json")
    await conn.execute(
        insert(partner_task_history).values(
            id=uuid4(),
            task_id=current.id,
            revision=current.revision,
            actor_id=actor.id,
            action=action,
            reason=reason,
            before=previous.model_dump(mode="json") if previous else None,
            after=data,
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    )
    await conn.execute(
        insert(outbox).values(
            event_id=uuid4(),
            actor_id=actor.id,
            object_id=current.id,
            object_type="partner_task",
            action="partner_task." + action,
            result="success",
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    )
    if actor.internal and action != "withdraw":
        await enqueue(
            conn,
            order_id=current.order_id,
            object_id=current.id,
            actor_id=actor.id,
            kind="partner_task." + action,
            audience="partner",
            partner_id=current.partner_id,
            partner_task_id=current.id,
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    elif actor.kind == "partner":
        await enqueue(
            conn,
            order_id=current.order_id,
            object_id=current.id,
            actor_id=actor.id,
            kind="partner_task." + action,
            audience="internal",
            partner_id=None,
            partner_task_id=current.id,
            occurred_at=current.updated_at,
            correlation_id=correlation,
        )
    await conn.execute(
        insert(idempotency).values(
            actor_id=actor.id,
            operation=reservation.operation,
            key_hash=reservation.key_digest,
            request_hash=reservation.payload_digest,
            order_id=current.order_id,
            response=data,
            etag=current.tag,
        )
    )
    await conn.execute(
        update(orders)
        .where(orders.c.id == current.order_id)
        .values(
            revision=orders.c.revision + 1,
            updated_at=current.updated_at,
        )
    )


class PartnerTaskService:
    def __init__(
        self, engine: AsyncEngine, clock: Callable[[], datetime], storage: FileStoragePort
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.storage = storage

    async def create(
        self,
        actor: Actor,
        order_id: UUID,
        draft: PartnerTaskDraft,
        verified: VerifiedParty,
        key: str,
        correlation: UUID,
    ) -> PartnerTaskSnapshot:
        manager(actor)
        if verified.kind != "partner" or verified.user_id != draft.partner_id:
            raise forbidden()
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn,
                actor,
                f"partner-task:create:{order_id}",
                key,
                draft.model_dump(mode="json"),
                PartnerTaskSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            if operation.prior is not None:
                await select_task(conn, actor, order_id, operation.prior.id)
                return operation.prior
            if (
                order["archived_at"]
                or order["blocked_at"]
                or order["state"] in ("delivered", "cancelled")
            ):
                raise ApiFailure(409, "ORDER_PROTECTED", "Заказ закрыт для изменений")
            if not await task_member(conn, order_id, draft.partner_id):
                raise forbidden()
            if draft.stage_id is not None:
                exists_stage = await conn.scalar(
                    select(order_stages.c.id).where(
                        order_stages.c.id == draft.stage_id,
                        order_stages.c.order_id == order_id,
                        order_stages.c.retired_at.is_(None),
                        order_stages.c.state.not_in(("completed", "skipped")),
                    )
                )
                if exists_stage is None:
                    raise not_found()
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        insert(partner_tasks)
                        .values(
                            id=uuid4(),
                            order_id=order_id,
                            **draft.model_dump(),
                            state="assigned",
                            created_by=actor.id,
                            created_at=now,
                            updated_at=now,
                        )
                        .returning(*partner_tasks.c)
                    )
                )
                .mappings()
                .one()
            )
            result = PartnerTaskSnapshot.model_validate(row)
            await remember(conn, actor, None, result, operation, "assign", None, correlation)
            return result

    async def get(self, actor: Actor, order_id: UUID, task_id: UUID) -> PartnerTaskSnapshot:
        actor.require("orders.partner_tasks.read")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, lock=True)
            return await select_task(conn, actor, order_id, task_id)

    async def list_tasks(
        self,
        actor: Actor,
        order_id: UUID | None,
        page: int,
        size: int,
        state: TaskState | None = None,
    ) -> dict[str, Any]:
        actor.require("orders.partner_tasks.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise invalid("Некорректная страница")
        if (
            actor.internal
            and not actor.full_view
            or actor.kind not in ("employee", "administrator", "partner")
        ):
            raise forbidden()
        conditions: list[ColumnElement[bool]] = [orders.c.deleted_at.is_(None)]
        if order_id is not None:
            conditions.append(partner_tasks.c.order_id == order_id)
        if state is not None:
            conditions.append(partner_tasks.c.state == state)
        if actor.internal:
            conditions.append(scope(actor))
        if actor.kind == "partner":
            conditions.extend(
                [
                    partner_tasks.c.partner_id == actor.id,
                    partner_tasks.c.state != "withdrawn",
                    exists(
                        select(participants.c.user_id).where(
                            participants.c.order_id == partner_tasks.c.order_id,
                            participants.c.user_id == actor.id,
                            participants.c.kind == "partner",
                        )
                    ),
                ]
            )
        source = partner_tasks.join(orders, orders.c.id == partner_tasks.c.order_id)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                if order_id is not None:
                    await find(conn, actor, order_id)
                count = await conn.scalar(
                    select(func.count()).select_from(source).where(*conditions)
                )
                rows = (
                    await conn.execute(
                        select(partner_tasks)
                        .select_from(source)
                        .where(*conditions)
                        .order_by(partner_tasks.c.created_at.desc(), partner_tasks.c.id.desc())
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                ).mappings()
                return {
                    "data": [
                        projection(actor, PartnerTaskSnapshot.model_validate(r)) for r in rows
                    ],
                    "totalItems": count,
                    "page": page,
                    "pageSize": size,
                }

    async def _verify_results(
        self,
        conn: AsyncConnection,
        task: PartnerTaskSnapshot,
        links: Sequence[UUID],
    ) -> list[tuple[UUID, UUID]]:
        if not links:
            return []
        if len(links) > 100 or len(links) != len(set(links)):
            raise invalid("Повтор результата или слишком много файлов")
        rows = (
            (
                await conn.execute(
                    select(document_links).where(
                        document_links.c.order_id == task.order_id,
                        document_links.c.partner_task_id == task.id,
                        document_links.c.partner_id == task.partner_id,
                        document_links.c.id.in_(links),
                        document_links.c.state == "active",
                        document_links.c.category == "partner",
                        document_links.c.created_by == task.partner_id,
                    )
                )
            )
            .mappings()
            .all()
        )
        if len(rows) != len(links):
            raise ApiFailure(
                409, "TASK_RESULT_NOT_READY", "Результат не закреплён за данным заданием"
            )
        documents = [snapshot(r).intent for r in rows]
        gate = asyncio.Semaphore(4)

        async def verify(i: DocumentIntent) -> tuple[UUID, UUID]:
            async with gate:
                receipt = await self.storage.lookup_pin(i)
                if receipt is None:
                    raise ApiFailure(
                        409, "TASK_RESULT_NOT_READY", "Хранилище не подтвердило результат"
                    )
                confirm_pin(i, receipt)
                return i.id, i.version_id

        try:
            async with asyncio.timeout(5):
                result = await asyncio.gather(
                    *(verify(i) for i in documents), return_exceptions=True
                )
            verified = []
            for item in result:
                if isinstance(item, BaseException):
                    raise item
                verified.append(item)
            return verified
        except (UnknownPinResult, TimeoutError):
            raise ApiFailure(
                503, "FILE_STORAGE_UNAVAILABLE", "Хранилище не подтвердило результат"
            ) from None

    async def command(
        self,
        actor: Actor,
        order_id: UUID,
        task_id: UUID,
        action: TaskAction,
        key: str,
        if_match: str | None,
        correlation: UUID,
        *,
        reason: str | None = None,
        result_links: Sequence[UUID] = (),
        result_text: str | None = None,
    ) -> PartnerTaskSnapshot:
        if actor.internal:
            manager(actor)
        else:
            actor.require("orders.partner_tasks.execute")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn,
                actor,
                f"partner-task:{task_id}:{action}",
                key,
                {
                    "reason": reason,
                    "result_links": [str(i) for i in result_links],
                    "result_text": result_text,
                    "if_match": if_match,
                },
                PartnerTaskSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            current = await select_task(conn, actor, order_id, task_id)
            if operation.prior is not None:
                return operation.prior
            if action != "withdraw" and (
                order["archived_at"]
                or order["blocked_at"]
                or order["state"] in ("delivered", "cancelled")
            ):
                raise ApiFailure(409, "ORDER_PROTECTED", "Заказ закрыт для изменений")
            etag_check(if_match, current.tag)
            if (result_links or result_text is not None) and action != "submit":
                raise invalid("Результат передаётся только при отправке работы")
            if result_text is not None and (not result_text.strip() or len(result_text) > 10000):
                raise invalid("Введите непустой текст результата до 10000 символов")
            verified_result = bool(result_links) or (
                not current.requires_material and bool(result_text)
            )
            # Verify transition and actor first, before any storage access. Then verify receipts.
            next_state = transition(
                actor,
                current,
                action,
                member=True,
                reason=reason,
                verified_result=verified_result,
            )
            pins = (
                await self._verify_results(conn, current, result_links)
                if action == "submit"
                else []
            )
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(partner_tasks)
                        .where(partner_tasks.c.id == task_id)
                        .values(
                            state=next_state,
                            revision=current.revision + 1,
                            updated_at=now,
                        )
                        .returning(*partner_tasks.c)
                    )
                )
                .mappings()
                .one()
            )
            result = PartnerTaskSnapshot.model_validate(row)
            if action == "submit":
                await conn.execute(
                    insert(partner_task_submissions).values(
                        task_id=task_id,
                        submission_revision=result.revision,
                        actor_id=actor.id,
                        text=result_text,
                        created_at=now,
                    )
                )
            if pins:
                await conn.execute(
                    insert(partner_task_results),
                    [
                        {
                            "task_id": task_id,
                            "submission_revision": result.revision,
                            "link_id": link,
                            "version_id": version,
                            "created_at": now,
                        }
                        for link, version in pins
                    ],
                )
            await remember(conn, actor, current, result, operation, action, reason, correlation)
            return result

    async def patch(
        self,
        actor: Actor,
        order_id: UUID,
        task_id: UUID,
        changes: dict[str, Any],
        key: str,
        if_match: str | None,
        correlation: UUID,
    ) -> PartnerTaskSnapshot:
        manager(actor)
        allowed = {"title", "instructions", "requires_material", "deadline_at", "deadline_date"}
        if not changes or changes.keys() - allowed:
            raise invalid("Нет допустимых изменений задания")
        payload = {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in changes.items()}
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn,
                actor,
                f"partner-task:patch:{task_id}",
                key,
                {**payload, "if_match": if_match},
                PartnerTaskSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            current = await select_task(conn, actor, order_id, task_id)
            if operation.prior is not None:
                return operation.prior
            if (
                order["archived_at"]
                or order["blocked_at"]
                or current.state in ("completed", "withdrawn", "declined")
            ):
                raise ApiFailure(409, "TASK_PROTECTED", "Задание закрыто для изменений")
            etag_check(if_match, current.tag)
            if current.state not in ("assigned", "rework") and changes.keys() & {
                "title",
                "instructions",
                "requires_material",
            }:
                raise ApiFailure(409, "TASK_PROTECTED", "Изменение работы требует явной доработки")
            try:
                updated = PartnerTaskSnapshot.model_validate({**current.model_dump(), **changes})
            except ValidationError:
                raise invalid("Некорректные поля задания") from None
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(partner_tasks)
                        .where(partner_tasks.c.id == task_id)
                        .values(
                            title=updated.title,
                            instructions=updated.instructions,
                            requires_material=updated.requires_material,
                            deadline_at=updated.deadline_at,
                            deadline_date=updated.deadline_date,
                            revision=current.revision + 1,
                            updated_at=now,
                        )
                        .returning(*partner_tasks.c)
                    )
                )
                .mappings()
                .one()
            )
            result = PartnerTaskSnapshot.model_validate(row)
            action = (
                "deadline.update"
                if changes.keys() <= {"deadline_at", "deadline_date"}
                else "update"
            )
            await remember(conn, actor, current, result, operation, action, None, correlation)
            return result

    async def history(
        self,
        actor: Actor,
        order_id: UUID,
        task_id: UUID,
        page: int,
        size: int,
    ) -> dict[str, Any]:
        actor.require("orders.partner_tasks.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, lock=True)
            await select_task(conn, actor, order_id, task_id)
            conditions = [partner_task_history.c.task_id == task_id]
            total = await conn.scalar(
                select(func.count()).select_from(partner_task_history).where(*conditions)
            )
            events = (
                (
                    await conn.execute(
                        select(partner_task_history)
                        .where(*conditions)
                        .order_by(partner_task_history.c.revision.desc())
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                )
                .mappings()
                .all()
            )
            revisions = [r["revision"] for r in events if r["action"] == "submit"]
            submissions = {}
            outputs: dict[int, list[dict[str, str]]] = {}
            if revisions:
                rows = (
                    await conn.execute(
                        select(partner_task_submissions).where(
                            partner_task_submissions.c.task_id == task_id,
                            partner_task_submissions.c.submission_revision.in_(revisions),
                        )
                    )
                ).mappings()
                submissions = {r["submission_revision"]: r["text"] for r in rows}
                source = partner_task_results.join(
                    document_links, document_links.c.id == partner_task_results.c.link_id
                )
                conditions2 = [
                    partner_task_results.c.task_id == task_id,
                    partner_task_results.c.submission_revision.in_(revisions),
                    document_links.c.partner_task_id == task_id,
                ]
                if not actor.internal:
                    conditions2.extend(
                        [
                            document_links.c.state == "active",
                            document_links.c.partner_id == actor.id,
                        ]
                    )
                for row in (
                    await conn.execute(
                        select(
                            partner_task_results.c.submission_revision,
                            partner_task_results.c.link_id,
                            partner_task_results.c.version_id,
                        )
                        .select_from(source)
                        .where(*conditions2)
                    )
                ).mappings():
                    outputs.setdefault(row["submission_revision"], []).append(
                        {
                            "linkId": str(row["link_id"]),
                            "versionId": str(row["version_id"]),
                        }
                    )
            return {
                "data": [
                    {
                        "id": str(r["id"]),
                        "revision": r["revision"],
                        "action": r["action"],
                        "state": r["after"]["state"],
                        "reason": r["reason"],
                        "createdAt": r["occurred_at"].isoformat().replace("+00:00", "Z"),
                        **(
                            {"actorId": str(r["actor_id"])}
                            if actor.internal or actor.id == r["actor_id"]
                            else {}
                        ),
                        **(
                            {
                                "resultText": submissions[r["revision"]],
                                "results": outputs.get(r["revision"], []),
                            }
                            if r["revision"] in submissions
                            else {}
                        ),
                    }
                    for r in events
                ],
                "totalItems": total,
                "page": page,
                "pageSize": size,
            }
