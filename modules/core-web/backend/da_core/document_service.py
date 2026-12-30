"""Transactional logical document service; the storage port has no transport yet."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import ColumnElement

from da_core.discussions import visibility_from_row
from da_core.errors import ApiFailure, etag_check, forbidden, not_found
from da_core.idempotency import Reservation, reserve
from da_core.material_models import document_approvals, document_history, document_links
from da_core.materials_domain import (
    ApprovalDecision,
    ApprovalMode,
    Category,
    Decision,
    DocumentIntent,
    DocumentVisibility,
    GroupName,
    PinReceipt,
    approval_role,
    approval_satisfied,
    can_see_document,
    confirm_pin,
    require_active,
)
from da_core.models import idempotency, outbox
from da_core.notification_events import enqueue
from da_core.order_models import orders
from da_core.order_service import find
from da_core.orders_domain import Actor
from da_core.partner_access import task_clause, task_grant, validate_target
from da_core.partner_models import partner_tasks
from da_core.production_models import order_stages


class DocumentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    file_id: UUID
    version_id: UUID
    stage_id: UUID | None = None
    category: Category
    group: GroupName | None = None
    required: StrictBool = False
    visibility: DocumentVisibility
    approval_mode: ApprovalMode = "none"
    replaces_id: UUID | None = None
    replace_match: str | None = None


class DocumentSnapshot(BaseModel):
    intent: DocumentIntent
    revision: int
    created_by: UUID
    replaces_id: UUID | None
    replaces_revision: int | None = None

    @property
    def tag(self) -> str:
        return f'"{self.intent.id}:{self.revision}"'

    def projection(self, actor: Actor) -> dict[str, Any]:
        i = self.intent
        data: dict[str, Any] = {
            "id": str(i.id),
            "fileId": str(i.file_id),
            "versionId": str(i.version_id),
            "category": i.category,
            "group": i.group,
            "required": i.required,
            "approvalMode": i.approval_mode,
            "state": i.state,
            "name": i.name,
            "size": i.size,
            "sha256": i.sha256,
            "revision": self.revision,
        }
        if actor.internal:
            data.update(
                {
                    "stageId": str(i.stage_id) if i.stage_id else None,
                    "audiences": sorted(i.visibility.audiences),
                    "partnerId": str(i.visibility.partner_id) if i.visibility.partner_id else None,
                    **(
                        {"partnerTaskId": str(i.visibility.partner_task_id)}
                        if i.visibility.partner_task_id
                        else {}
                    ),
                    "replacesId": str(self.replaces_id) if self.replaces_id else None,
                }
            )
        if actor.kind == "partner":
            data["ownResult"] = self.created_by == actor.id and i.category == "partner"
        return data


class FileStoragePort(Protocol):
    """Implement only against a reviewed B protocol. Pin identity is the link ID."""

    async def pin(self, intent: DocumentIntent, bearer: str) -> PinReceipt: ...
    async def lookup_pin(self, intent: DocumentIntent) -> PinReceipt | None: ...


class UnknownPinResult(Exception):
    """B may have committed; never assume absence or delete the protected intent."""


def snapshot(row: Any) -> DocumentSnapshot:
    return DocumentSnapshot(
        intent=DocumentIntent(
            id=row["id"],
            order_id=row["order_id"],
            stage_id=row["stage_id"],
            file_id=row["file_id"],
            version_id=row["version_id"],
            category=row["category"],
            group=row["group_name"],
            required=row["required"],
            visibility=visibility_from_row(row),
            approval_mode=row["approval_mode"],
            state=row["state"],
            sha256=row["sha256"],
            size=row["file_size"],
            file_visibility=row["file_visibility"],
            name=row["file_name"],
        ),
        revision=row["revision"],
        created_by=row["created_by"],
        replaces_id=row["replaces_id"],
        replaces_revision=row["replaces_revision"],
    )


def manage(actor: Actor) -> None:
    actor.require("orders.documents.manage", internal=True)
    actor.require("orders.documents.read")
    if not actor.full_view:
        raise forbidden()


def writeable(order: Any) -> None:
    if order["archived_at"] or order["blocked_at"]:
        raise ApiFailure(409, "ORDER_PROTECTED", "Заказ закрыт для изменений")


async def validate_scope(conn: AsyncConnection, actor: Actor, intent: DocumentIntent) -> None:
    grant = await task_grant(conn, actor, intent.order_id, intent.visibility.partner_task_id)
    if not can_see_document(actor, intent.visibility, partner_task_access=grant):
        raise forbidden()


async def validate_write_target(conn: AsyncConnection, intent: DocumentIntent) -> None:
    if intent.visibility.partner_id is not None:
        await validate_target(
            conn,
            intent.order_id,
            intent.visibility.partner_id,
            intent.visibility.partner_task_id,
            intent.stage_id,
        )
    if (
        intent.approval_mode in ("employee", "both")
        and "internal" not in intent.visibility.audiences
    ):
        raise ApiFailure(422, "VALIDATION_ERROR", "Сотрудник должен видеть согласуемый файл")
    if intent.approval_mode in ("client", "both") and "client" not in intent.visibility.audiences:
        raise ApiFailure(422, "VALIDATION_ERROR", "Клиент должен видеть согласуемый файл")
    if intent.stage_id is None:
        return
    stage = (
        (
            await conn.execute(
                select(order_stages).where(
                    order_stages.c.id == intent.stage_id,
                    order_stages.c.order_id == intent.order_id,
                    order_stages.c.retired_at.is_(None),
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if stage is None:
        raise not_found()
    if stage["state"] in ("completed", "skipped"):
        raise ApiFailure(409, "STAGE_PROTECTED", "Сначала верните этап на доработку")
    if "approvals" in stage["readiness"] and stage["approval_mode"] is None:
        raise ApiFailure(409, "APPROVAL_MODE_REQUIRED", "Укажите режим согласования в процессе")
    if intent.approval_mode != (stage["approval_mode"] or "none"):
        raise ApiFailure(422, "APPROVAL_MODE_MISMATCH", "Режим согласования задаётся в процессе")


async def get_link(conn: AsyncConnection, order_id: UUID, link_id: UUID) -> DocumentSnapshot:
    row = (
        (
            await conn.execute(
                select(document_links)
                .where(
                    document_links.c.order_id == order_id,
                    document_links.c.id == link_id,
                )
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise not_found()
    return snapshot(row)


async def record(
    conn: AsyncConnection,
    actor: Actor,
    previous: DocumentSnapshot | None,
    current: DocumentSnapshot,
    action: str,
    now: datetime,
    correlation: UUID,
) -> None:
    # Business history includes metadata; D audit never contains filename, hash or content.
    await conn.execute(
        insert(document_history).values(
            id=uuid4(),
            order_id=current.intent.order_id,
            link_id=current.intent.id,
            actor_id=actor.id,
            action=action,
            occurred_at=now,
            correlation_id=correlation,
            before=previous.model_dump(mode="json") if previous else None,
            after=current.model_dump(mode="json"),
        )
    )
    await conn.execute(
        insert(outbox).values(
            event_id=uuid4(),
            actor_id=actor.id,
            object_id=current.intent.id,
            object_type="document",
            action=action,
            result="success",
            occurred_at=now,
            correlation_id=correlation,
        )
    )
    if action in ("document.approval", "document.confirm", "document.retire"):
        for audience in current.intent.visibility.audiences:
            await enqueue(
                conn,
                order_id=current.intent.order_id,
                object_id=current.intent.id,
                actor_id=actor.id,
                kind=action,
                audience=audience,
                partner_id=current.intent.visibility.partner_id if audience == "partner" else None,
                partner_task_id=current.intent.visibility.partner_task_id,
                occurred_at=now,
                correlation_id=correlation,
            )
    await conn.execute(
        update(orders)
        .where(orders.c.id == current.intent.order_id)
        .values(
            revision=orders.c.revision + 1,
            updated_at=now,
        )
    )


async def store_key(
    conn: AsyncConnection,
    actor: Actor,
    reservation: Reservation[DocumentSnapshot],
    current: DocumentSnapshot,
) -> None:
    await conn.execute(
        insert(idempotency).values(
            actor_id=actor.id,
            operation=reservation.operation,
            key_hash=reservation.key_digest,
            request_hash=reservation.payload_digest,
            order_id=current.intent.order_id,
            response=current.model_dump(mode="json"),
            etag=current.tag,
        )
    )


class DocumentService:
    def __init__(
        self,
        engine: AsyncEngine,
        clock: Callable[[], datetime],
        storage: FileStoragePort,
        refresh_actor: Callable[[str], Awaitable[Actor]],
        partner_task_id: UUID | None = None,
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.storage = storage
        self.refresh_actor = refresh_actor
        self.partner_task_id = partner_task_id

    def _pin_authorize(self, actor: Actor) -> None:
        if self.partner_task_id is None:
            manage(actor)
            return
        if actor.kind != "partner":
            raise forbidden()
        for permission in (
            "orders.partner_tasks.read",
            "orders.partner_tasks.execute",
            "orders.documents.read",
            "files.read",
        ):
            actor.require(permission)

    async def _pin_scope(
        self,
        conn: AsyncConnection,
        actor: Actor,
        intent: DocumentIntent,
        *,
        creator: UUID | None = None,
        mutating: bool = True,
    ) -> None:
        if self.partner_task_id is None:
            return
        if (
            intent.visibility.partner_task_id != self.partner_task_id
            or intent.visibility.partner_id != actor.id
            or intent.visibility.audiences != frozenset({"internal", "partner"})
            or intent.category != "partner"
            or intent.stage_id is not None
            or intent.required
            or intent.approval_mode != "none"
            or (creator is not None and creator != actor.id)
        ):
            raise forbidden()
        if not await task_grant(conn, actor, intent.order_id, self.partner_task_id):
            raise not_found()
        state = await conn.scalar(
            select(partner_tasks.c.state).where(
                partner_tasks.c.id == self.partner_task_id,
            )
        )
        if mutating and state != "accepted":
            raise ApiFailure(409, "TASK_TRANSITION_CONFLICT", "Сначала примите работу")

    async def attach_partner_result(
        self,
        actor: Actor,
        order_id: UUID,
        file_id: UUID,
        version_id: UUID,
        key: str,
        correlation: UUID,
        bearer: str,
    ) -> DocumentSnapshot:
        if self.partner_task_id is None:
            raise forbidden()
        draft = DocumentDraft(
            file_id=file_id,
            version_id=version_id,
            category="partner",
            visibility=DocumentVisibility(
                audiences=frozenset({"internal", "partner"}),
                partner_id=actor.id,
                partner_task_id=self.partner_task_id,
            ),
        )
        return await self.attach(actor, order_id, draft, key, correlation, bearer)

    async def reserve_link(
        self,
        actor: Actor,
        order_id: UUID,
        draft: DocumentDraft,
        key: str,
        correlation: UUID,
    ) -> DocumentSnapshot:
        self._pin_authorize(actor)
        # Sets must be canonical for idempotent requests across process restarts.
        payload = draft.model_dump(mode="json")
        payload["visibility"]["audiences"] = sorted(draft.visibility.audiences)
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn, actor, f"POST /orders/{order_id}/documents", key, payload, DocumentSnapshot
            )
            order = await find(conn, actor, order_id, lock=True)
            if operation.prior is not None:
                current = await get_link(conn, order_id, operation.prior.intent.id)
                await validate_scope(conn, actor, current.intent)
                await self._pin_scope(
                    conn,
                    actor,
                    current.intent,
                    creator=current.created_by,
                    mutating=current.intent.state == "pending",
                )
                if current.intent.state == "pending":
                    # Mark every additional PUT before crossing the service boundary.
                    # A rejection can release only a link with no other attempt.
                    writeable(order)
                    await validate_write_target(conn, current.intent)
                    now = self.clock()
                    retry_row = (
                        (
                            await conn.execute(
                                update(document_links)
                                .where(document_links.c.id == current.intent.id)
                                .values(revision=current.revision + 1, updated_at=now)
                                .returning(*document_links.c)
                            )
                        )
                        .mappings()
                        .one()
                    )
                    retried = snapshot(retry_row)
                    await record(
                        conn, actor, current, retried, "document.retry_pin", now, correlation
                    )
                    return retried
                return current
            writeable(order)
            intent = DocumentIntent(
                id=uuid4(),
                order_id=order_id,
                **draft.model_dump(exclude={"replaces_id", "replace_match"}),
            )
            await validate_scope(conn, actor, intent)
            await self._pin_scope(conn, actor, intent)
            await validate_write_target(conn, intent)
            replacement_revision = None
            if draft.replaces_id:
                if self.partner_task_id is not None:
                    raise forbidden()
                previous = await get_link(conn, order_id, draft.replaces_id)
                await validate_scope(conn, actor, previous.intent)
                require_active(previous.intent)
                etag_check(draft.replace_match, previous.tag)
                replacement_revision = previous.revision
                if (
                    previous.intent.file_id != intent.file_id
                    or previous.intent.version_id == intent.version_id
                    or previous.intent.stage_id != intent.stage_id
                    or previous.intent.approval_mode != intent.approval_mode
                    or previous.intent.visibility.partner_task_id
                    != intent.visibility.partner_task_id
                ):
                    raise ApiFailure(
                        422, "INVALID_REPLACEMENT", "Укажите новую версию того же файла и этапа"
                    )
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        pg_insert(document_links)
                        .values(
                            id=intent.id,
                            order_id=order_id,
                            stage_id=intent.stage_id,
                            file_id=intent.file_id,
                            version_id=intent.version_id,
                            category=intent.category,
                            group_name=intent.group,
                            required=intent.required,
                            visible_internal="internal" in intent.visibility.audiences,
                            visible_client="client" in intent.visibility.audiences,
                            partner_id=intent.visibility.partner_id,
                            partner_task_id=intent.visibility.partner_task_id,
                            approval_mode=intent.approval_mode,
                            state="pending",
                            replaces_id=draft.replaces_id,
                            replaces_revision=replacement_revision,
                            created_by=actor.id,
                            created_at=now,
                            updated_at=now,
                        )
                        .on_conflict_do_nothing()
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise ApiFailure(409, "DOCUMENT_EXISTS", "Версия уже связана с этой областью")
            current = snapshot(row)
            await record(conn, actor, None, current, "document.reserve", now, correlation)
            await store_key(conn, actor, operation, current)
            return current

    async def _confirm(
        self,
        actor: Actor,
        pending: DocumentSnapshot,
        receipt: PinReceipt,
        correlation: UUID,
    ) -> DocumentSnapshot:
        self._pin_authorize(actor)
        async with self.engine.begin() as conn:
            order = await find(conn, actor, pending.intent.order_id, lock=True)
            current = await get_link(conn, pending.intent.order_id, pending.intent.id)
            await validate_scope(conn, actor, current.intent)
            await self._pin_scope(
                conn,
                actor,
                current.intent,
                creator=current.created_by,
                mutating=current.intent.state == "pending",
            )
            confirmed = confirm_pin(current.intent, receipt)
            if current.intent.state == "active":
                return current
            writeable(order)
            await validate_write_target(conn, current.intent)
            previous = None
            if current.replaces_id:
                previous = await get_link(conn, current.intent.order_id, current.replaces_id)
                await validate_scope(conn, actor, previous.intent)
                require_active(previous.intent)
                if previous.revision != current.replaces_revision:
                    raise ApiFailure(
                        412,
                        "STALE_VERSION",
                        "Исходная связь изменилась; закрепление сохранено до сверки",
                    )
            now = self.clock()
            if previous:
                retired = (
                    (
                        await conn.execute(
                            update(document_links)
                            .where(
                                document_links.c.id == previous.intent.id,
                            )
                            .values(
                                state="retired",
                                retired_at=now,
                                updated_at=now,
                                revision=previous.revision + 1,
                            )
                            .returning(*document_links.c)
                        )
                    )
                    .mappings()
                    .one()
                )
                await record(
                    conn,
                    actor,
                    previous,
                    snapshot(retired),
                    "document.replace_previous",
                    now,
                    correlation,
                )
            row = (
                (
                    await conn.execute(
                        update(document_links)
                        .where(
                            document_links.c.id == current.intent.id,
                        )
                        .values(
                            state="active",
                            sha256=confirmed.sha256,
                            file_size=confirmed.size,
                            file_visibility=confirmed.file_visibility,
                            file_name=confirmed.name,
                            revision=current.revision + 1,
                            updated_at=now,
                        )
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one()
            )
            result = snapshot(row)
            await record(conn, actor, current, result, "document.confirm", now, correlation)
            return result

    async def _fresh(self, expected: Actor, bearer: str) -> Actor:
        fresh = await self.refresh_actor(bearer)
        if fresh.id != expected.id or fresh.kind != expected.kind:
            raise forbidden()
        self._pin_authorize(fresh)
        return fresh

    async def _cancel_first_rejection(
        self, actor: Actor, pending: DocumentSnapshot, correlation: UUID
    ) -> None:
        if pending.revision != 1:
            return  # A previous or concurrent PUT may have committed.
        async with self.engine.begin() as conn:
            # Release our failed reservation even if the order was locked or
            # access changed while B was processing. No new business access.
            await conn.scalar(
                select(orders.c.id).where(orders.c.id == pending.intent.order_id).with_for_update()
            )
            current = await get_link(conn, pending.intent.order_id, pending.intent.id)
            if current.intent.state != "pending" or current.revision != 1:
                return
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(document_links)
                        .where(document_links.c.id == current.intent.id)
                        .values(state="cancelled", revision=current.revision + 1, updated_at=now)
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one()
            )
            await record(
                conn, actor, current, snapshot(row), "document.cancel_pin", now, correlation
            )

    async def attach(
        self,
        actor: Actor,
        order_id: UUID,
        draft: DocumentDraft,
        key: str,
        correlation: UUID,
        bearer: str,
    ) -> DocumentSnapshot:
        actor = await self._fresh(actor, bearer)
        pending = await self.reserve_link(actor, order_id, draft, key, correlation)
        if pending.intent.state == "active":
            return pending
        if pending.intent.state != "pending":
            raise ApiFailure(409, "DOCUMENT_STATE_CONFLICT", "Связь уже закрыта")
        try:
            receipt = await self.storage.pin(pending.intent, bearer)
        except UnknownPinResult:
            # Unknown is a durable pending result, not a successful link or proof of failure.
            return await self.pending_for_actor(
                await self._fresh(actor, bearer), order_id, pending.intent.id
            )
        except ApiFailure as error:
            if error.status in (403, 404, 409):
                await self._cancel_first_rejection(actor, pending, correlation)
            raise
        return await self._confirm(await self._fresh(actor, bearer), pending, receipt, correlation)

    async def pending_for_actor(
        self, actor: Actor, order_id: UUID, link_id: UUID
    ) -> DocumentSnapshot:
        self._pin_authorize(actor)
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            await self._pin_scope(
                conn,
                actor,
                current.intent,
                creator=current.created_by,
                mutating=current.intent.state == "pending",
            )
            return current

    async def reconcile(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
        correlation: UUID,
        bearer: str,
    ) -> DocumentSnapshot:
        actor = await self._fresh(actor, bearer)
        pending = await self.pending_for_actor(actor, order_id, link_id)
        if pending.intent.state != "pending":
            return pending
        try:
            receipt = await self.storage.lookup_pin(pending.intent)
        except UnknownPinResult:
            receipt = None
        fresh = await self._fresh(actor, bearer)
        if receipt is None:
            return await self.pending_for_actor(fresh, order_id, link_id)
        return await self._confirm(fresh, pending, receipt, correlation)

    async def version_protected(self, file_id: UUID, version_id: UUID) -> bool:
        # Trusted service boundary must fail closed on any database error; no public endpoint.
        async with self.engine.connect() as conn:
            return bool(
                await conn.scalar(
                    select(
                        exists(
                            select(document_links.c.id).where(
                                document_links.c.file_id == file_id,
                                document_links.c.version_id == version_id,
                                document_links.c.state != "cancelled",
                            )
                        )
                    )
                )
            )

    async def approve(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
        version_id: UUID,
        decision: Decision,
        reason: Annotated[str, StringConstraints(max_length=4000)] | None,
        key: str,
        if_match: str | None,
        correlation: UUID,
    ) -> DocumentSnapshot:
        actor.require("orders.documents.read")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"approve:{order_id}:{link_id}",
                key,
                {
                    "version_id": str(version_id),
                    "decision": decision,
                    "reason": reason,
                    "if_match": if_match,
                },
                DocumentSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            role = approval_role(actor, current.intent.approval_mode)
            require_active(current.intent)
            if version_id != current.intent.version_id:
                raise ApiFailure(409, "VERSION_CONFLICT", "Версия документа изменилась")
            if reservation.prior is not None:
                return reservation.prior
            writeable(order)
            await validate_write_target(conn, current.intent)
            etag_check(if_match, current.tag)
            if decision not in ("approved", "rejected") or (
                reason is not None and len(reason) > 4000
            ):
                raise ApiFailure(422, "VALIDATION_ERROR", "Недопустимое решение или причина")
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(document_links)
                        .where(
                            document_links.c.id == link_id,
                        )
                        .values(
                            revision=current.revision + 1,
                            updated_at=now,
                        )
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one()
            )
            result = snapshot(row)
            await conn.execute(
                insert(document_approvals).values(
                    id=uuid4(),
                    link_id=link_id,
                    version_id=version_id,
                    actor_id=actor.id,
                    role=role,
                    decision=decision,
                    revision=result.revision,
                    reason=reason,
                    occurred_at=now,
                    correlation_id=correlation,
                )
            )
            await record(conn, actor, current, result, "document.approval", now, correlation)
            await store_key(conn, actor, reservation, result)
            return result

    async def satisfied(self, actor: Actor, order_id: UUID, link_id: UUID) -> bool:
        actor.require("orders.documents.read")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            require_active(current.intent)
            rows = (
                await conn.execute(
                    select(document_approvals).where(
                        document_approvals.c.link_id == link_id,
                        document_approvals.c.version_id == current.intent.version_id,
                    )
                )
            ).mappings()
            return approval_satisfied(
                current.intent.approval_mode,
                link_id,
                current.intent.version_id,
                (
                    ApprovalDecision.model_validate(
                        {k: r[k] for k in ApprovalDecision.model_fields}
                    )
                    for r in rows
                ),
            )

    async def retire(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
        key: str,
        if_match: str | None,
        correlation: UUID,
    ) -> DocumentSnapshot:
        """A tombstone never unpins historical versions, even with no approvals."""
        manage(actor)
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn,
                actor,
                f"retire:{order_id}:{link_id}",
                key,
                {"if_match": if_match},
                DocumentSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            if operation.prior is not None:
                return operation.prior
            writeable(order)
            require_active(current.intent)
            await validate_write_target(conn, current.intent)
            etag_check(if_match, current.tag)
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(document_links)
                        .where(
                            document_links.c.id == link_id,
                        )
                        .values(
                            state="retired",
                            retired_at=now,
                            updated_at=now,
                            revision=current.revision + 1,
                        )
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one()
            )
            result = snapshot(row)
            await record(conn, actor, current, result, "document.retire", now, correlation)
            await store_key(conn, actor, operation, result)
            return result

    async def list_links(
        self,
        actor: Actor,
        order_id: UUID,
        page: int,
        size: int,
        stage_id: UUID | None,
        partner_task_id: UUID | None = None,
    ) -> dict[str, Any]:
        actor.require("orders.documents.read")
        if page < 1 or not 1 <= size <= 100 or (page - 1) * size > 2**63 - 1:
            raise ApiFailure(422, "VALIDATION_ERROR", "Некорректная страница")
        if (
            actor.internal
            and not actor.full_view
            or actor.kind == "partner"
            and partner_task_id is None
        ):
            raise forbidden()
        conditions = [document_links.c.order_id == order_id]
        if actor.internal:
            conditions.extend(
                [document_links.c.visible_internal.is_(True), document_links.c.state != "cancelled"]
            )
        elif actor.kind == "partner":
            conditions.extend(
                [
                    document_links.c.partner_id == actor.id,
                    document_links.c.partner_task_id == partner_task_id,
                    (document_links.c.state == "active")
                    | (
                        (document_links.c.state == "pending")
                        & (document_links.c.created_by == actor.id)
                        & (document_links.c.category == "partner")
                    ),
                ]
            )
            if stage_id is not None:
                raise forbidden()
        else:
            conditions.extend(
                [document_links.c.visible_client.is_(True), document_links.c.state == "active"]
            )
            if stage_id is not None or partner_task_id is not None:
                raise forbidden()  # No external discovery of internal stage UUIDs.
        if stage_id is not None:
            conditions.append(document_links.c.stage_id == stage_id)
        if partner_task_id is not None:
            conditions.append(document_links.c.partner_task_id == partner_task_id)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await find(conn, actor, order_id)
                if actor.kind == "partner" and not await task_grant(
                    conn, actor, order_id, partner_task_id
                ):
                    raise not_found()
                count = await conn.scalar(
                    select(func.count()).select_from(document_links).where(*conditions)
                )
                rows = (
                    await conn.execute(
                        select(document_links)
                        .where(*conditions)
                        .order_by(document_links.c.created_at, document_links.c.id)
                        .offset((page - 1) * size)
                        .limit(size)
                    )
                ).mappings()
                return {
                    "data": [snapshot(row).projection(actor) for row in rows],
                    "totalItems": count,
                    "page": page,
                    "pageSize": size,
                }

    async def replace(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
        new_version: UUID,
        key: str,
        if_match: str | None,
        correlation: UUID,
        bearer: str,
    ) -> DocumentSnapshot:
        actor = await self._fresh(actor, bearer)
        current = await self.pending_for_actor(actor, order_id, link_id)
        old = current.intent
        draft = DocumentDraft(
            file_id=old.file_id,
            version_id=new_version,
            stage_id=old.stage_id,
            category=old.category,
            group=old.group,
            required=old.required,
            visibility=old.visibility,
            approval_mode=old.approval_mode,
            replaces_id=link_id,
            replace_match=if_match,
        )
        return await self.attach(actor, order_id, draft, key, correlation, bearer)

    async def patch_link(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
        changes: dict[str, Any],
        key: str,
        if_match: str | None,
        correlation: UUID,
    ) -> DocumentSnapshot:
        manage(actor)
        if not changes or changes.keys() - {"category", "group", "required", "visibility"}:
            raise ApiFailure(422, "VALIDATION_ERROR", "Нет допустимых изменений")
        canonical = dict(changes)
        if "visibility" in canonical:
            vis = canonical["visibility"]
            canonical["visibility"] = {
                "audiences": sorted(vis.audiences),
                "partner_id": str(vis.partner_id) if vis.partner_id else None,
                "partner_task_id": str(vis.partner_task_id) if vis.partner_task_id else None,
            }
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = await reserve(
                conn,
                actor,
                f"patch-document:{order_id}:{link_id}",
                key,
                {**canonical, "if_match": if_match},
                DocumentSnapshot,
            )
            order = await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            if operation.prior is not None:
                return current
            writeable(order)
            require_active(current.intent)
            etag_check(if_match, current.tag)
            desired = DocumentIntent.model_validate({**current.intent.model_dump(), **changes})
            if (
                current.intent.visibility.partner_task_id is not None
                and desired.visibility.partner_task_id != current.intent.visibility.partner_task_id
            ):
                raise ApiFailure(
                    409, "TASK_SCOPE_IMMUTABLE", "Для другой задачи создайте отдельную связь"
                )
            await validate_scope(conn, actor, desired)
            await validate_write_target(conn, desired)
            if desired.file_visibility == "internal" and desired.visibility.audiences - {
                "internal"
            }:
                raise forbidden()
            if (
                desired.approval_mode in ("employee", "both")
                and "internal" not in desired.visibility.audiences
            ):
                raise ApiFailure(
                    422, "VALIDATION_ERROR", "Сотрудник должен видеть согласуемый файл"
                )
            if (
                desired.approval_mode in ("client", "both")
                and "client" not in desired.visibility.audiences
            ):
                raise ApiFailure(422, "VALIDATION_ERROR", "Клиент должен видеть согласуемый файл")
            duplicate = await conn.scalar(
                select(
                    exists(
                        select(document_links.c.id).where(
                            document_links.c.id != link_id,
                            document_links.c.order_id == order_id,
                            document_links.c.stage_id.is_not_distinct_from(desired.stage_id),
                            document_links.c.file_id == desired.file_id,
                            document_links.c.version_id == desired.version_id,
                            document_links.c.category == desired.category,
                            document_links.c.group_name.is_not_distinct_from(desired.group),
                            document_links.c.partner_id.is_not_distinct_from(
                                desired.visibility.partner_id
                            ),
                            document_links.c.partner_task_id.is_not_distinct_from(
                                desired.visibility.partner_task_id
                            ),
                            document_links.c.state.in_(("active", "pending")),
                        )
                    )
                )
            )
            if duplicate:
                raise ApiFailure(409, "DOCUMENT_EXISTS", "Версия уже связана с этой областью")
            now = self.clock()
            row = (
                (
                    await conn.execute(
                        update(document_links)
                        .where(document_links.c.id == link_id)
                        .values(
                            category=desired.category,
                            group_name=desired.group,
                            required=desired.required,
                            visible_internal="internal" in desired.visibility.audiences,
                            visible_client="client" in desired.visibility.audiences,
                            partner_id=desired.visibility.partner_id,
                            partner_task_id=desired.visibility.partner_task_id,
                            revision=current.revision + 1,
                            updated_at=now,
                        )
                        .returning(*document_links.c)
                    )
                )
                .mappings()
                .one()
            )
            result = snapshot(row)
            await record(conn, actor, current, result, "document.patch", now, correlation)
            await store_key(conn, actor, operation, result)
            return result

    async def list_approvals(
        self,
        actor: Actor,
        order_id: UUID,
        link_id: UUID,
    ) -> dict[str, Any]:
        actor.require("orders.documents.read")
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, lock=True)
            current = await get_link(conn, order_id, link_id)
            await validate_scope(conn, actor, current.intent)
            if not actor.internal:
                require_active(current.intent)
            rows = (
                (
                    await conn.execute(
                        select(document_approvals)
                        .where(
                            document_approvals.c.link_id == link_id,
                            document_approvals.c.version_id == current.intent.version_id,
                        )
                        .order_by(document_approvals.c.revision)
                    )
                )
                .mappings()
                .all()
            )
            return {
                "satisfied": current.intent.state == "active"
                and approval_satisfied(
                    current.intent.approval_mode,
                    link_id,
                    current.intent.version_id,
                    (
                        ApprovalDecision.model_validate(
                            {k: r[k] for k in ApprovalDecision.model_fields}
                        )
                        for r in rows
                    ),
                ),
                "data": [
                    {
                        "id": str(r["id"]),
                        "versionId": str(r["version_id"]),
                        "actorId": str(r["actor_id"]),
                        "role": r["role"],
                        "decision": r["decision"],
                        "reason": r["reason"] if actor.internal or r["role"] == "client" else None,
                        "createdAt": r["occurred_at"].isoformat().replace("+00:00", "Z"),
                    }
                    for r in rows
                ],
            }

    async def version_access(
        self, actor: Actor, order_id: UUID, file_id: UUID, version_id: UUID
    ) -> bool:
        if (
            actor.internal
            and not actor.full_view
            or actor.kind == "partner"
            and "orders.partner_tasks.read" not in actor.permissions
        ):
            return False
        condition: ColumnElement[bool]
        if actor.internal:
            condition = document_links.c.visible_internal.is_(True)
        elif actor.kind == "partner":
            condition = (
                task_clause(order_id, actor.id, document_links.c.partner_task_id)
                & (document_links.c.partner_id == actor.id)
                & document_links.c.partner_task_id.is_not(None)
            )
        else:
            condition = document_links.c.visible_client.is_(True)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                try:
                    await find(conn, actor, order_id)
                except ApiFailure as failure:
                    if failure.status == 404:
                        return False
                    raise
                return bool(
                    await conn.scalar(
                        select(
                            exists(
                                select(document_links.c.id).where(
                                    document_links.c.order_id == order_id,
                                    document_links.c.file_id == file_id,
                                    document_links.c.version_id == version_id,
                                    document_links.c.state.in_(
                                        ("active", "retired") if actor.internal else ("active",)
                                    ),
                                    condition,
                                )
                            )
                        )
                    )
                )
