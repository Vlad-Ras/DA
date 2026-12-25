"""Transactional production commands, with a single order lock for graph invariants."""

from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from da_core.document_service import FileStoragePort
from da_core.errors import ApiFailure, etag_check, forbidden, not_found
from da_core.file_storage import FileStorageClient
from da_core.idempotency import reserve
from da_core.material_models import document_links, order_comments
from da_core.materials_readiness import conditions_ready
from da_core.models import idempotency, outbox, versions, workflows
from da_core.notification_events import enqueue
from da_core.order_models import order_history, orders
from da_core.order_service import (
    OrderResult,
    OrderService,
    OrderSnapshot,
    find,
    load_snapshots,
    project,
    project_replay,
    remember,
    write_fields,
)
from da_core.orders_domain import (
    Actor,
    OrderDraft,
    VerifiedParty,
    field_visible,
    invalid,
    validate_values,
)
from da_core.production_domain import (
    ApprovalMode,
    ProductionGraph,
    StageSpec,
    WorkflowVersion,
    claim_stage,
    conflict,
    order_transition,
    reason_required,
    stage_transition,
)
from da_core.production_models import order_relations, order_stages, stage_dependencies
from da_core.template_fields import snapshot_definitions
from da_core.workflows import DraftStageInput, PatchStageInput, WorkflowInput


class StageSnapshot(BaseModel):
    id: UUID
    template_stage_id: UUID | None
    name: str
    external_status: str
    position: int
    required: bool
    readiness: list[str]
    approval_mode: ApprovalMode | None = None
    dependencies: list[UUID]
    state: str
    assignee_id: UUID | None
    accepted: bool
    deadline_at: datetime | None
    deadline_date: date | None
    needs_review: bool

    def spec(self) -> StageSpec:
        return StageSpec.model_validate(
            {k: v for k, v in self.model_dump().items() if k in StageSpec.model_fields}
        )


class StageMutation(BaseModel):
    order_id: UUID
    revision: int
    stage: StageSnapshot
    positions: dict[UUID, int]

    @property
    def tag(self) -> str:
        return f'"{self.order_id}:{self.revision}"'


class StageListMutation(BaseModel):
    order_id: UUID
    revision: int
    stages: list[StageSnapshot]

    @property
    def tag(self) -> str:
        return f'"{self.order_id}:{self.revision}"'


async def load_stages(conn: AsyncConnection, order_id: UUID) -> list[StageSnapshot]:
    rows = (
        (
            await conn.execute(
                select(order_stages)
                .where(order_stages.c.order_id == order_id, order_stages.c.retired_at.is_(None))
                .order_by(order_stages.c.position)
            )
        )
        .mappings()
        .all()
    )
    ids = [row["id"] for row in rows]
    if not ids:
        return []
    deps: dict[UUID, list[UUID]] = {uid: [] for uid in ids}
    for row in (
        await conn.execute(
            select(stage_dependencies)
            .where(
                stage_dependencies.c.order_id == order_id, stage_dependencies.c.stage_id.in_(ids)
            )
            .order_by(stage_dependencies.c.dependency_id)
        )
    ).mappings():
        deps[row["stage_id"]].append(row["dependency_id"])
    return [StageSnapshot.model_validate({**row, "dependencies": deps[row["id"]]}) for row in rows]


def graph_for(stages: Sequence[StageSnapshot]) -> ProductionGraph:
    return ProductionGraph(stage.spec() for stage in stages)


def satisfied(stages: Sequence[StageSnapshot]) -> set[UUID]:
    return {stage.id for stage in stages if stage.state in ("completed", "skipped")}


async def refresh_ready(conn: AsyncConnection, stages: Sequence[StageSnapshot]) -> None:
    ready = graph_for(stages).ready(satisfied(stages))
    for stage in stages:
        if stage.state in ("pending", "ready"):
            state = "ready" if stage.id in ready else "pending"
            if state != stage.state:
                await conn.execute(
                    update(order_stages).where(order_stages.c.id == stage.id).values(state=state)
                )


async def reset_for_rework(
    conn: AsyncConnection, stages: Sequence[StageSnapshot], stage_id: UUID
) -> None:
    graph = graph_for(stages)
    affected = graph.descendants(stage_id)
    for stage in stages:
        if stage.id == stage_id or stage.id in affected:
            # Previously accepted assignment remains attributable but must be accepted anew.
            await conn.execute(
                update(order_stages)
                .where(order_stages.c.id == stage.id)
                .values(
                    state="pending",
                    accepted=False,
                    needs_review=True,
                )
            )
    changed = await load_stages_for_rows(conn, stages)
    await refresh_ready(conn, changed)


async def load_stages_for_rows(
    conn: AsyncConnection, stages: Sequence[StageSnapshot]
) -> list[StageSnapshot]:
    order_id = await conn.scalar(
        select(order_stages.c.order_id).where(order_stages.c.id == stages[0].id)
    )
    assert order_id is not None
    return await load_stages(conn, order_id)


class ProductionService:
    def __init__(self, service: OrderService, storage: FileStoragePort | None = None) -> None:
        self.storage = storage or FileStorageClient()
        self.orders = service
        self.engine = service.engine

    async def apply_version(
        self,
        actor: Actor,
        order_id: UUID,
        workflow_id: UUID,
        version_id: UUID,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
    ) -> OrderResult:
        actor.require("orders.stages.manage", internal=True)
        if not actor.full_view:
            raise forbidden()
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"PUT /api/v1/orders/{order_id}/workflow",
                key,
                {
                    "workflow_id": str(workflow_id),
                    "version_id": str(version_id),
                    "if_match": if_match,
                },
                OrderSnapshot,
            )
            row = await find(conn, actor, order_id, lock=True)
            if reservation.prior is not None:
                return await project_replay(conn, actor, reservation.prior, self.orders.timezone)
            previous = (await load_snapshots(conn, [row]))[0]
            etag_check(if_match, previous.tag)
            if previous.state != "draft" or previous.archived_at or previous.blocked_at:
                raise conflict("Версию можно назначить только доступному черновику")
            old = await load_stages(conn, order_id)
            if any(s.state not in ("pending", "ready") or s.assignee_id for s in old):
                raise conflict("Есть защищённые этапы")
            ids_with_history = {s.id for s in old}
            if ids_with_history:
                protected = await conn.scalar(
                    select(document_links.c.id)
                    .where(
                        document_links.c.order_id == order_id,
                        document_links.c.stage_id.in_(ids_with_history),
                        document_links.c.state != "cancelled",
                    )
                    .limit(1)
                )
                discussion = await conn.scalar(
                    select(order_comments.c.id)
                    .where(
                        order_comments.c.order_id == order_id,
                        order_comments.c.stage_id.in_(ids_with_history),
                    )
                    .limit(1)
                )
                if protected is not None or discussion is not None:
                    raise conflict("Этапы имеют материалы или обсуждения")
            archived = await conn.scalar(
                select(workflows.c.archived).where(workflows.c.id == workflow_id).with_for_update()
            )
            if archived is None:
                raise not_found()
            if archived:
                raise conflict("Архивный шаблон нельзя применять к новым заказам")
            value = await conn.scalar(
                select(versions.c.snapshot).where(
                    versions.c.workflow_id == workflow_id, versions.c.id == version_id
                )
            )
            if value is None:
                raise not_found()
            version = WorkflowVersion.model_validate(value)
            now = self.orders.clock()
            await conn.execute(
                update(order_stages)
                .where(order_stages.c.order_id == order_id, order_stages.c.retired_at.is_(None))
                .values(retired_at=now)
            )
            ids = {s.id: uuid4() for s in version.stages}
            for stage in version.stages:
                await conn.execute(
                    insert(order_stages).values(
                        id=ids[stage.id],
                        order_id=order_id,
                        template_stage_id=stage.id,
                        name=stage.name,
                        external_status=stage.external_status,
                        position=stage.position,
                        required=stage.required,
                        readiness=list(stage.readiness),
                        approval_mode=stage.approval_mode,
                        state="pending" if stage.dependencies else "ready",
                    )
                )
            for stage in version.stages:
                for dependency in stage.dependencies:
                    await conn.execute(
                        insert(stage_dependencies).values(
                            order_id=order_id, stage_id=ids[stage.id], dependency_id=ids[dependency]
                        )
                    )
            # Keep individual fields and validate retained template values.
            individual = [d for d in previous.definitions if d.template_definition_id is None]
            fields = individual + snapshot_definitions(version.field_definitions)
            vals = {d.id: previous.values[d.id] for d in individual if d.id in previous.values}
            for d in fields:
                if d.template_definition_id is None:
                    continue
                for source in previous.definitions:
                    if (
                        source.template_definition_id == d.template_definition_id
                        and source.kind == d.kind
                    ):
                        if source.id in previous.values:
                            # Incompatible values prevent application.
                            vals[d.id] = previous.values[source.id]
            values = validate_values(fields, vals, require_required=False)
            await write_fields(conn, order_id, fields, values)
            updated = (
                (
                    await conn.execute(
                        update(orders)
                        .where(orders.c.id == order_id)
                        .values(
                            workflow_id=workflow_id,
                            workflow_version_id=version_id,
                            revision=previous.revision + 1,
                            updated_at=now,
                        )
                        .returning(*orders.c)
                    )
                )
                .mappings()
                .one()
            )
            result = (await load_snapshots(conn, [updated]))[0]
            await remember(
                conn,
                actor,
                reservation,
                result,
                previous,
                "order.workflow.apply",
                now,
                correlation_id,
            )
            return project(actor, result, self.orders.timezone)

    async def stage_command(
        self,
        actor: Actor,
        order_id: UUID,
        stage_id: UUID,
        action: str,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
        *,
        reason: str | None = None,
        assignee: VerifiedParty | None = None,
        claimed_assignee: UUID | None = None,
        verifier: Callable[[UUID], Awaitable[VerifiedParty]] | None = None,
        deadline_at: datetime | None = None,
        deadline_date: date | None = None,
    ) -> StageMutation:
        permission = (
            "orders.stages.assign"
            if action == "assign"
            else (
                "orders.stages.manage"
                if action in ("skip", "rework", "deadline.update")
                else "orders.stages.execute"
            )
        )
        actor.require(permission, internal=True)
        payload = {
            "action": action,
            "if_match": if_match,
            "reason": reason,
            "assignee": str(claimed_assignee)
            if claimed_assignee
            else (str(assignee.user_id) if assignee else None),
            "deadline_at": deadline_at.isoformat() if deadline_at else None,
            "deadline_date": deadline_date.isoformat() if deadline_date else None,
        }
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn, actor, f"stage:{order_id}:{stage_id}:{action}", key, payload, StageMutation
            )
            row = await find(conn, actor, order_id, lock=True)
            previous = (await load_snapshots(conn, [row]))[0]
            # Recheck current scope and assignee before replaying a command.
            stages = await load_stages(conn, order_id)
            stage = next((s for s in stages if s.id == stage_id), None)
            if stage is None:
                raise not_found()
            if reservation.prior is not None:
                return reservation.prior
            if (
                action in ("accept", "refuse", "start", "complete")
                and stage.assignee_id != actor.id
            ):
                raise forbidden()
            etag_check(if_match, previous.tag)
            if (
                previous.archived_at
                or previous.blocked_at
                or previous.state not in ("draft", "active")
            ):
                raise conflict("Заказ недоступен для этой операции")
            if action not in ("assign", "deadline.update") and previous.state != "active":
                raise conflict("Заказ ещё не в работе")
            if stage.state in ("completed", "skipped") and action != "rework":
                raise conflict("Этап уже завершён")
            ready = stage.id in graph_for(stages).ready(satisfied(stages))
            changes: dict[str, Any] = {}
            if action == "claim":
                changes = {
                    "assignee_id": claim_stage(
                        stage.state, actor.id, stage.assignee_id, dependencies_ready=ready
                    ),
                    "accepted": True,
                }
            elif action == "assign":
                if claimed_assignee is not None:
                    if verifier is None:
                        raise ApiFailure(503, "AUTH_UNAVAILABLE", "Проверка сотрудника недоступна")
                    assignee = await verifier(claimed_assignee)
                    if assignee.user_id != claimed_assignee:
                        raise ApiFailure(503, "AUTH_UNAVAILABLE", "Личность сотрудника не совпала")
                if assignee is None or assignee.kind != "employee":
                    raise invalid("Требуется сотрудник")
                if assignee.user_id != previous.created_by and not any(
                    p.user_id == assignee.user_id and p.kind == "employee" for p in previous.parties
                ):
                    raise forbidden()
                changes = {"assignee_id": assignee.user_id, "accepted": False}
                if stage.state == "in_progress":
                    changes["state"] = "ready" if ready else "pending"
            elif action == "accept":
                if stage.accepted:
                    raise conflict("Назначение уже принято")
                changes = {"accepted": True}
            elif action == "refuse":
                reason_required(reason)
                changes = {"assignee_id": None, "accepted": False}
                if stage.state == "in_progress":
                    changes["state"] = "ready" if ready else "pending"
            elif action == "deadline.update":
                if deadline_at is not None and deadline_date is not None:
                    raise invalid("Один вид срока")
                changes = {"deadline_at": deadline_at, "deadline_date": deadline_date}
            else:
                material_ready = True
                if action == "complete":
                    material_ready = await conditions_ready(
                        conn, order_id, stage_id, stage.readiness, stage.approval_mode, self.storage
                    )
                state = stage_transition(
                    stage.state,
                    action,
                    accepted_owner=stage.accepted and stage.assignee_id == actor.id,
                    dependencies_ready=ready,
                    conditions_ready=material_ready,
                    required=stage.required,
                    reason=reason,
                )
                if action == "rework":
                    await reset_for_rework(conn, stages, stage_id)
                else:
                    changes = {"state": state, "needs_review": False}
            if changes:
                await conn.execute(
                    update(order_stages).where(order_stages.c.id == stage_id).values(**changes)
                )
            await refresh_ready(conn, await load_stages(conn, order_id))
            now = self.orders.clock()
            await conn.execute(
                update(orders)
                .where(orders.c.id == order_id)
                .values(revision=previous.revision + 1, updated_at=now)
            )
            current = await load_stages(conn, order_id)
            result = StageMutation(
                order_id=order_id,
                revision=previous.revision + 1,
                stage=next(s for s in current if s.id == stage_id),
                positions={s.id: s.position for s in current},
            )
            event = {
                "stageId": str(stage_id),
                "reason": reason,
                "before": [s.model_dump(mode="json") for s in stages],
                "after": [s.model_dump(mode="json") for s in current],
            }
            await conn.execute(
                insert(order_history).values(
                    id=uuid4(),
                    order_id=order_id,
                    actor_id=actor.id,
                    action="stage." + action,
                    occurred_at=now,
                    correlation_id=correlation_id,
                    before=event["before"],
                    after=event,
                )
            )
            await conn.execute(
                insert(outbox).values(
                    event_id=uuid4(),
                    actor_id=actor.id,
                    object_id=order_id,
                    object_type="order",
                    action="stage." + action,
                    result="success",
                    occurred_at=now,
                    correlation_id=correlation_id,
                )
            )
            if action in ("assign", "deadline.update") and result.stage.assignee_id:
                await enqueue(
                    conn,
                    order_id=order_id,
                    object_id=stage_id,
                    actor_id=actor.id,
                    kind="stage." + action,
                    audience="internal",
                    partner_id=None,
                    occurred_at=now,
                    correlation_id=correlation_id,
                    targets={result.stage.assignee_id},
                )
            await conn.execute(
                insert(idempotency).values(
                    actor_id=actor.id,
                    operation=reservation.operation,
                    key_hash=reservation.key_digest,
                    request_hash=reservation.payload_digest,
                    order_id=order_id,
                    response=result.model_dump(mode="json"),
                    etag=result.tag,
                )
            )
            return result

    async def order_command(
        self,
        actor: Actor,
        order_id: UUID,
        action: str,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
        *,
        reason: str | None = None,
        stage_id: UUID | None = None,
    ) -> OrderResult:
        actor.require("orders.lifecycle.manage", internal=True)
        if action == "reopen":
            actor.require("orders.defect.manage", internal=True)
        if not actor.full_view:
            raise forbidden()
        payload = {
            "action": action,
            "if_match": if_match,
            "reason": reason,
            "stage_id": str(stage_id) if stage_id else None,
        }
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"POST /api/v1/orders/{order_id}/transitions",
                key,
                payload,
                OrderSnapshot,
            )
            row = await find(conn, actor, order_id, lock=True)
            if reservation.prior is not None:
                return await project_replay(conn, actor, reservation.prior, self.orders.timezone)
            previous = (await load_snapshots(conn, [row]))[0]
            etag_check(if_match, previous.tag)
            if previous.archived_at:
                raise conflict("Архивный заказ")
            now = self.orders.clock()
            stages = await load_stages(conn, order_id)
            changes: dict[str, Any]
            if action in ("block", "unblock"):
                reason_required(reason)
                if (previous.blocked_at is not None) == (action == "block"):
                    raise conflict("Блокировка уже в указанном состоянии")
                changes = {"blocked_at": now if action == "block" else None}
            else:
                if action == "start":
                    hidden = [d for d in previous.definitions if not field_visible(actor, d)]
                    try:
                        validate_values(
                            hidden,
                            {
                                d.id: previous.values[d.id]
                                for d in hidden
                                if d.id in previous.values
                            },
                            require_required=True,
                        )
                    except ApiFailure:
                        raise invalid("Скрытые характеристики не готовы к подтверждению") from None
                    validate_values(previous.definitions, previous.values, require_required=True)
                selected = next((s for s in stages if s.id == stage_id), None)
                ready = bool(stages) and all(
                    (not s.required or s.state == "completed") and s.state != "in_progress"
                    for s in stages
                )
                state = order_transition(
                    previous.state,
                    action,
                    has_version=previous.workflow_version_id is not None and bool(stages),
                    fields_ready=action == "start",
                    required_ready=ready,
                    selected_stage=selected is not None and selected.state == "completed",
                    reason=reason,
                    blocked=previous.blocked_at is not None,
                )
                if action == "reopen":
                    assert selected is not None
                    await reset_for_rework(conn, stages, selected.id)
                changes = {"state": state}
            updated = (
                (
                    await conn.execute(
                        update(orders)
                        .where(orders.c.id == order_id)
                        .values(**changes, revision=previous.revision + 1, updated_at=now)
                        .returning(*orders.c)
                    )
                )
                .mappings()
                .one()
            )
            result = (await load_snapshots(conn, [updated]))[0]
            details: dict[str, Any] = {
                "reason": reason,
                "stageId": str(stage_id) if stage_id else None,
            }
            if action == "reopen":
                details["previousStages"] = [s.model_dump(mode="json") for s in stages]
                details["newStages"] = [
                    s.model_dump(mode="json") for s in await load_stages(conn, order_id)
                ]
            await remember(
                conn,
                actor,
                reservation,
                result,
                previous,
                "order." + action,
                now,
                correlation_id,
                history_details=details,
            )
            return project(actor, result, self.orders.timezone)

    async def correction(
        self,
        actor: Actor,
        order_id: UUID,
        title: str,
        reason: str,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
    ) -> OrderResult:
        actor.require("orders.defect.manage", internal=True)
        actor.require("orders.write", internal=True)
        if not actor.full_view:
            raise forbidden()
        reason_required(reason)
        draft = OrderDraft(title=title)
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"POST /api/v1/orders/{order_id}/corrections",
                key,
                {"title": title, "reason": reason, "if_match": if_match},
                OrderSnapshot,
            )
            row = await find(conn, actor, order_id, lock=True)
            if reservation.prior is not None:
                return await project_replay(conn, actor, reservation.prior, self.orders.timezone)
            previous = (await load_snapshots(conn, [row]))[0]
            etag_check(if_match, previous.tag)
            if previous.state != "delivered" or previous.archived_at or previous.blocked_at:
                raise conflict("Коррекция доступна только для выданного заказа")
            now = self.orders.clock()
            result = await self.orders._create(conn, actor, draft, [], {}, [], now)
            await conn.execute(
                insert(order_relations).values(
                    source_id=order_id, target_id=result.id, reason=reason
                )
            )
            await conn.execute(
                update(orders)
                .where(orders.c.id == order_id)
                .values(revision=previous.revision + 1, updated_at=now)
            )
            await conn.execute(
                insert(order_history).values(
                    id=uuid4(),
                    order_id=order_id,
                    actor_id=actor.id,
                    action="order.correction.link",
                    occurred_at=now,
                    correlation_id=correlation_id,
                    before=previous.model_dump(mode="json"),
                    after={"reason": reason, "relatedOrderId": str(result.id)},
                )
            )
            await conn.execute(
                insert(outbox).values(
                    event_id=uuid4(),
                    actor_id=actor.id,
                    object_id=order_id,
                    object_type="order",
                    action="order.correction.link",
                    result="success",
                    occurred_at=now,
                    correlation_id=correlation_id,
                )
            )
            await remember(
                conn,
                actor,
                reservation,
                result,
                None,
                "order.correction.create",
                now,
                correlation_id,
                history_details={"reason": reason, "relatedOrderId": str(order_id)},
            )
            return project(actor, result, self.orders.timezone)

    async def list_stages(
        self, actor: Actor, order_id: UUID, page: int, page_size: int
    ) -> tuple[list[StageSnapshot], dict[UUID, int], int, str]:
        actor.require("orders.internal.read", internal=True)
        if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                row = await find(conn, actor, order_id)
                stages = await load_stages(conn, order_id)
        return (
            stages[(page - 1) * page_size : page * page_size],
            {s.id: s.position for s in stages},
            len(stages),
            f'"{order_id}:{row["revision"]}"',
        )

    async def replace_stages(
        self,
        actor: Actor,
        order_id: UUID,
        specs: list[PatchStageInput],
        key: str,
        if_match: str | None,
        correlation_id: UUID,
    ) -> StageListMutation:
        actor.require("orders.stages.manage", internal=True)
        if not actor.full_view:
            raise forbidden()
        WorkflowInput(
            name="Процесс",
            stages=[DraftStageInput.model_validate(s.model_dump(exclude={"id"})) for s in specs],
        )
        payload = {
            "stages": [s.model_dump(mode="json", exclude_unset=True) for s in specs],
            "if_match": if_match,
        }
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            reservation = await reserve(
                conn,
                actor,
                f"PUT /api/v1/orders/{order_id}/stages",
                key,
                payload,
                StageListMutation,
            )
            row = await find(conn, actor, order_id, lock=True)
            if reservation.prior is not None:
                return reservation.prior
            previous = (await load_snapshots(conn, [row]))[0]
            etag_check(if_match, previous.tag)
            if (
                previous.archived_at
                or previous.blocked_at
                or previous.state not in ("draft", "active", "paused")
            ):
                raise conflict("Заказ недоступен для изменения процесса")
            if previous.workflow_version_id is None:
                raise conflict("Сначала назначьте опубликованную версию")
            old = await load_stages(conn, order_id)
            by_id = {s.id: s for s in old}
            existing = [s.id for s in specs if s.id is not None]
            if len(existing) != len(set(existing)) or set(existing) - set(by_id):
                raise invalid("Неизвестный или повторный этап заказа")
            ids = {s.position: s.id or uuid4() for s in specs}
            graph = ProductionGraph(
                StageSpec(
                    id=ids[s.position],
                    name=s.name,
                    external_status=s.externalStatus,
                    position=s.position,
                    required=s.required,
                    readiness=tuple(s.readiness),
                    approval_mode=s.approvalMode,
                    dependencies=tuple(
                        ids[d]
                        for d in (
                            s.dependsOnPositions
                            if s.dependsOnPositions is not None
                            else ([] if s.position == 0 else [s.position - 1])
                        )
                    ),
                )
                for s in specs
            )
            protected_stage_ids = set(
                (
                    await conn.scalars(
                        select(document_links.c.stage_id)
                        .where(
                            document_links.c.order_id == order_id,
                            document_links.c.stage_id.is_not(None),
                            document_links.c.state != "cancelled",
                        )
                        .union(
                            select(order_comments.c.stage_id).where(
                                order_comments.c.order_id == order_id,
                                order_comments.c.stage_id.is_not(None),
                            )
                        )
                    )
                ).all()
            )
            changed: set[UUID] = set()
            for old_stage in old:
                new = graph.by_id.get(old_stage.id)
                protected = old_stage.assignee_id is not None or old_stage.state in (
                    "completed",
                    "in_progress",
                    "skipped",
                )
                if new is None:
                    if protected or old_stage.id in protected_stage_ids:
                        raise conflict(
                            "Нельзя исключать этап с назначением, материалами или обсуждениями"
                        )
                    changed.add(old_stage.id)
                    continue
                structural = (
                    set(new.dependencies) != set(old_stage.dependencies)
                    or new.required != old_stage.required
                    or list(new.readiness) != old_stage.readiness
                    or new.approval_mode != old_stage.approval_mode
                )
                if structural:
                    if old_stage.state in ("completed", "in_progress", "skipped"):
                        raise conflict("Сначала верните затронутый этап на доработку")
                    changed.add(old_stage.id)
            affected: set[UUID] = set()
            for uid in changed:
                if uid in graph.by_id:
                    affected |= graph.descendants(uid)
            if any(
                by_id[i].state in ("completed", "in_progress", "skipped")
                for i in affected
                if i in by_id
            ):
                raise conflict("Изменение затрагивает уже выполненные или начатые этапы")
            now = self.orders.clock()
            # Retired rows and the prior graph snapshot remain in business history.
            await conn.execute(
                update(order_stages)
                .where(order_stages.c.order_id == order_id, order_stages.c.retired_at.is_(None))
                .values(retired_at=now)
            )
            for stage in graph.stages:
                fields = {
                    "position": stage.position,
                    "name": stage.name,
                    "external_status": stage.external_status,
                    "required": stage.required,
                    "readiness": list(stage.readiness),
                    "approval_mode": stage.approval_mode,
                    "retired_at": None,
                }
                if stage.id in by_id:
                    if stage.id in changed or stage.id in affected:
                        fields.update(state="pending", accepted=False, needs_review=True)
                    await conn.execute(
                        update(order_stages).where(order_stages.c.id == stage.id).values(**fields)
                    )
                    await conn.execute(
                        delete(stage_dependencies).where(
                            stage_dependencies.c.order_id == order_id,
                            stage_dependencies.c.stage_id == stage.id,
                        )
                    )
                else:
                    await conn.execute(
                        insert(order_stages).values(
                            id=stage.id, order_id=order_id, state="pending", **fields
                        )
                    )
            for stage in graph.stages:
                for dep in stage.dependencies:
                    await conn.execute(
                        insert(stage_dependencies).values(
                            order_id=order_id, stage_id=stage.id, dependency_id=dep
                        )
                    )
            await refresh_ready(conn, await load_stages(conn, order_id))
            current = await load_stages(conn, order_id)
            result = StageListMutation(
                order_id=order_id, revision=previous.revision + 1, stages=current
            )
            await conn.execute(
                update(orders)
                .where(orders.c.id == order_id)
                .values(revision=result.revision, updated_at=now)
            )
            await conn.execute(
                insert(order_history).values(
                    id=uuid4(),
                    order_id=order_id,
                    actor_id=actor.id,
                    action="order.stages.replace",
                    occurred_at=now,
                    correlation_id=correlation_id,
                    before=[s.model_dump(mode="json") for s in old],
                    after={"stages": [s.model_dump(mode="json") for s in current]},
                )
            )
            await conn.execute(
                insert(outbox).values(
                    event_id=uuid4(),
                    actor_id=actor.id,
                    object_id=order_id,
                    object_type="order",
                    action="order.stages.replace",
                    result="success",
                    occurred_at=now,
                    correlation_id=correlation_id,
                )
            )
            await conn.execute(
                insert(idempotency).values(
                    actor_id=actor.id,
                    operation=reservation.operation,
                    key_hash=reservation.key_digest,
                    request_hash=reservation.payload_digest,
                    order_id=order_id,
                    response=result.model_dump(mode="json"),
                    etag=result.tag,
                )
            )
            return result
