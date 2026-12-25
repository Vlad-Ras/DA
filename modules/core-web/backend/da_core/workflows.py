"""First transactional use case: create and read a workflow draft."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from da_core.errors import ApiFailure, etag_check, not_found
from da_core.idempotency import reserve
from da_core.models import history, idempotency, outbox, stages, workflows
from da_core.orders_domain import Actor, invalid
from da_core.production_domain import ApprovalMode, ProductionGraph, ReadinessCondition, StageSpec

Name = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]


class DraftStageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    externalStatus: Name
    position: Annotated[StrictInt, Field(ge=0, le=9223372036854775807)]
    required: StrictBool = True
    readiness: list[ReadinessCondition] = ["manual"]
    approvalMode: ApprovalMode | None = None
    dependsOnPositions: list[Annotated[StrictInt, Field(ge=0)]] | None = None


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    stages: Annotated[list[DraftStageInput], Field(min_length=1)]

    @model_validator(mode="after")
    def check_positions(self) -> "WorkflowInput":
        if sorted(stage.position for stage in self.stages) != list(range(len(self.stages))):
            raise ValueError("Позиции этапов должны быть уникальны и начинаться с нуля")
        ids = {stage.position: uuid4() for stage in self.stages}
        specs = []
        for stage in self.stages:
            deps = stage.dependsOnPositions
            if deps is None:
                deps = [] if stage.position == 0 else [stage.position - 1]
            if any(d not in ids for d in deps):
                raise ValueError("Неизвестная позиция зависимости")
            specs.append(
                StageSpec(
                    id=ids[stage.position],
                    name=stage.name,
                    external_status=stage.externalStatus,
                    position=stage.position,
                    required=stage.required,
                    readiness=tuple(stage.readiness),
                    approval_mode=stage.approvalMode,
                    dependencies=tuple(ids[d] for d in deps),
                )
            )
        ProductionGraph(specs)
        return self


class DraftStage(DraftStageInput):
    id: UUID


class WorkflowView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    name: Name
    archived: bool
    stages: list[DraftStage]

    @model_validator(mode="after")
    def legacy_graph(self) -> "WorkflowView":
        for stage in self.stages:
            if stage.dependsOnPositions is None:
                stage.dependsOnPositions = [] if stage.position == 0 else [stage.position - 1]
        return self


def etag(object_id: UUID, revision: int) -> str:
    return f'"{object_id}:{revision}"'


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def request_digest(payload: WorkflowInput) -> str:
    return digest(
        json.dumps(
            payload.model_dump(mode="json", exclude_unset=True),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    )


async def create_workflow(
    engine: AsyncEngine,
    actor_id: UUID,
    key: str,
    payload: WorkflowInput,
    correlation_id: UUID,
) -> tuple[WorkflowView, str]:
    operation = "POST /api/v1/workflows"
    key_hash = digest(key.encode())
    body_hash = request_digest(payload)
    # Transaction-scoped, nonblocking reservation. The persisted unique key
    # then guarantees exactly one write across any number of workers.
    lock_key = int.from_bytes(
        hashlib.sha256(f"{actor_id}:{operation}:{key_hash}".encode()).digest()[:8],
        byteorder="big",
        signed=True,
    )
    async with engine.begin() as conn:
        acquired = await conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_key}
        )
        if not acquired:
            raise ApiFailure(409, "REQUEST_IN_PROGRESS", "Запрос ещё выполняется")
        match = (
            (idempotency.c.actor_id == actor_id)
            & (idempotency.c.operation == operation)
            & (idempotency.c.key_hash == key_hash)
        )
        previous = (await conn.execute(select(idempotency).where(match))).mappings().one_or_none()
        if previous is not None:
            if previous["request_hash"] != body_hash:
                raise ApiFailure(
                    422, "IDEMPOTENCY_CONFLICT", "Ключ уже использован для другого запроса"
                )
            return WorkflowView.model_validate(previous["response"]), str(previous["etag"])

        object_id = uuid4()
        now = datetime.now(UTC)
        tag = etag(object_id, 1)
        stage_rows = [
            DraftStage(id=uuid4(), **stage.model_dump())
            for stage in sorted(payload.stages, key=lambda stage: stage.position)
        ]
        view = WorkflowView(id=object_id, name=payload.name, archived=False, stages=stage_rows)
        snapshot = view.model_dump(mode="json")
        stage_rows = view.stages
        stage_ids = {stage.position: stage.id for stage in stage_rows}
        await conn.execute(insert(workflows).values(id=object_id, name=payload.name))
        await conn.execute(
            insert(stages),
            [
                {
                    "id": stage.id,
                    "workflow_id": object_id,
                    "name": stage.name,
                    "external_status": stage.externalStatus,
                    "position": stage.position,
                    "required": stage.required,
                    "dependencies": [str(stage_ids[d]) for d in stage.dependsOnPositions or []],
                    "readiness": stage.readiness,
                    "approval_mode": stage.approvalMode,
                }
                for stage in stage_rows
            ],
        )
        await conn.execute(
            insert(history).values(
                id=uuid4(),
                workflow_id=object_id,
                actor_id=actor_id,
                action="workflow.create",
                occurred_at=now,
                correlation_id=correlation_id,
                snapshot=snapshot,
            )
        )
        # Persist only durable facts; do not store the Bearer token. D delivery
        # awaits agreement on an actor/time/correlation-aware service envelope.
        await conn.execute(
            insert(outbox).values(
                event_id=uuid4(),
                actor_id=actor_id,
                object_id=object_id,
                object_type="workflow",
                action="workflow.create",
                occurred_at=now,
                correlation_id=correlation_id,
                result="success",
            )
        )
        await conn.execute(
            insert(idempotency).values(
                actor_id=actor_id,
                operation=operation,
                key_hash=key_hash,
                request_hash=body_hash,
                object_id=object_id,
                response=snapshot,
                etag=tag,
            )
        )
    return view, tag


async def get_workflow(engine: AsyncEngine, workflow_id: UUID) -> tuple[WorkflowView, str]:
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            rows = await read_drafts(conn, [workflow_id])
    if not rows:
        raise not_found()
    return rows[0].view, rows[0].tag


class PatchStageInput(DraftStageInput):
    id: UUID | None = None


class WorkflowPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    stages: Annotated[list[PatchStageInput], Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def check_patch(self) -> "WorkflowPatch":
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Нет изменений или недопустимое null")
        if self.stages is not None:
            WorkflowInput(
                name="Проверка",
                stages=[
                    DraftStageInput.model_validate(s.model_dump(exclude={"id"}))
                    for s in self.stages
                ],
            )
        return self


class WorkflowRevision(BaseModel):
    view: WorkflowView
    revision: int

    @property
    def tag(self) -> str:
        return etag(self.view.id, self.revision)


async def read_drafts(conn: AsyncConnection, ids: list[UUID]) -> list[WorkflowRevision]:
    if not ids:
        return []
    roots = (await conn.execute(select(workflows).where(workflows.c.id.in_(ids)))).mappings().all()
    rows = (
        (
            await conn.execute(
                select(stages)
                .where(stages.c.workflow_id.in_(ids))
                .order_by(stages.c.workflow_id, stages.c.position)
            )
        )
        .mappings()
        .all()
    )
    members: dict[UUID, list[Any]] = {uid: [] for uid in ids}
    for row in rows:
        members[row["workflow_id"]].append(row)
    result = []
    for root in roots:
        items = members[root["id"]]
        positions = {str(s["id"]): s["position"] for s in items}
        view = WorkflowView(
            id=root["id"],
            name=root["name"],
            archived=root["archived"],
            stages=[
                DraftStage.model_validate(
                    {
                        "id": s["id"],
                        "name": s["name"],
                        "externalStatus": s["external_status"],
                        "position": s["position"],
                        "required": s["required"],
                        "readiness": s["readiness"],
                        "approvalMode": s["approval_mode"],
                        "dependsOnPositions": [positions[str(i)] for i in s["dependencies"]]
                        if s["dependencies"] is not None
                        else None,
                    }
                )
                for s in items
            ],
        )
        result.append(WorkflowRevision(view=view, revision=root["revision"]))
    by_id = {r.view.id: r for r in result}
    return [by_id[i] for i in ids if i in by_id]


async def list_workflows(
    engine: AsyncEngine, actor: Actor, page: int, page_size: int
) -> dict[str, Any]:
    actor.require("workflows.read", internal=True)
    if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
        raise invalid("Некорректная страница")
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            total = await conn.scalar(select(func.count()).select_from(workflows))
            ids = list(
                (
                    await conn.execute(
                        select(workflows.c.id)
                        .order_by(workflows.c.created_at.desc(), workflows.c.id.desc())
                        .offset((page - 1) * page_size)
                        .limit(page_size)
                    )
                ).scalars()
            )
            result = await read_drafts(conn, ids)
    return {
        "data": [r.view.model_dump(mode="json") for r in result],
        "totalItems": total,
        "page": page,
        "pageSize": page_size,
    }


async def mutate_workflow(
    engine: AsyncEngine,
    actor: Actor,
    workflow_id: UUID,
    key: str,
    if_match: str | None,
    correlation_id: UUID,
    *,
    patch: WorkflowPatch | None = None,
    archive: bool = False,
) -> WorkflowRevision:
    actor.require("workflows.write", internal=True)
    operation = "POST archive" if archive else "PATCH workflow"
    async with engine.begin() as conn:
        reservation = await reserve(
            conn,
            actor,
            f"{operation}:{workflow_id}",
            key,
            {
                "if_match": if_match,
                "patch": patch.model_dump(mode="json", exclude_unset=True) if patch else None,
            },
            WorkflowRevision,
        )
        root = (
            (
                await conn.execute(
                    select(workflows).where(workflows.c.id == workflow_id).with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if root is None:
            raise not_found()
        if reservation.prior is not None:
            return reservation.prior
        previous = (await read_drafts(conn, [workflow_id]))[0]
        etag_check(if_match, previous.tag)
        if previous.view.archived:
            raise ApiFailure(409, "WORKFLOW_ARCHIVED", "Шаблон уже архивирован")
        now = datetime.now(UTC)
        changes: dict[str, Any] = {"updated_at": now, "revision": root["revision"] + 1}
        if archive:
            changes["archived"] = True
        elif patch is not None:
            if patch.name is not None:
                changes["name"] = patch.name
            if patch.stages is not None:
                explicit = [s.id for s in patch.stages if s.id is not None]
                if len(set(explicit)) != len(explicit) or set(explicit) - {
                    s.id for s in previous.view.stages
                }:
                    raise invalid("Неизвестный или повторный этап")
                ids = {s.position: s.id or uuid4() for s in patch.stages}
                await conn.execute(delete(stages).where(stages.c.workflow_id == workflow_id))
                await conn.execute(
                    insert(stages),
                    [
                        {
                            "id": ids[s.position],
                            "workflow_id": workflow_id,
                            "name": s.name,
                            "external_status": s.externalStatus,
                            "position": s.position,
                            "required": s.required,
                            "readiness": s.readiness,
                            "approval_mode": s.approvalMode,
                            "dependencies": [
                                str(ids[d])
                                for d in (
                                    s.dependsOnPositions
                                    if s.dependsOnPositions is not None
                                    else ([] if s.position == 0 else [s.position - 1])
                                )
                            ],
                        }
                        for s in patch.stages
                    ],
                )
        else:
            raise invalid("Нет изменений")
        await conn.execute(update(workflows).where(workflows.c.id == workflow_id).values(**changes))
        result = (await read_drafts(conn, [workflow_id]))[0]
        snapshot = result.model_dump(mode="json")
        action = "workflow.archive" if archive else "workflow.update"
        await conn.execute(
            insert(history).values(
                id=uuid4(),
                workflow_id=workflow_id,
                actor_id=actor.id,
                action=action,
                occurred_at=now,
                correlation_id=correlation_id,
                snapshot={"before": previous.model_dump(mode="json"), "after": snapshot},
            )
        )
        await conn.execute(
            insert(outbox).values(
                event_id=uuid4(),
                actor_id=actor.id,
                object_id=workflow_id,
                object_type="workflow",
                action=action,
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
                object_id=workflow_id,
                response=snapshot,
                etag=result.tag,
            )
        )
        return result
