"""First transactional use case: create and read a workflow draft."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.errors import ApiFailure
from da_core.models import history, idempotency, outbox, stages, workflows

Name = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]


class DraftStageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    externalStatus: Name
    position: Annotated[StrictInt, Field(ge=0, le=9223372036854775807)]


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    stages: Annotated[list[DraftStageInput], Field(min_length=1)]

    @model_validator(mode="after")
    def check_positions(self) -> "WorkflowInput":
        if sorted(stage.position for stage in self.stages) != list(range(len(self.stages))):
            raise ValueError("Позиции этапов должны быть уникальны и начинаться с нуля")
        return self


class DraftStage(DraftStageInput):
    id: UUID


class WorkflowView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    name: Name
    archived: bool
    stages: list[DraftStage]


def etag(object_id: UUID, revision: int) -> str:
    return f'"{object_id}:{revision}"'


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def request_digest(payload: WorkflowInput) -> str:
    return digest(
        json.dumps(
            payload.model_dump(mode="json"),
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
        # One statement gives a consistent snapshot of the draft and stages.
        query = (
            select(
                workflows.c.id,
                workflows.c.name,
                workflows.c.archived,
                workflows.c.revision,
                stages.c.id.label("stage_id"),
                stages.c.name.label("stage_name"),
                stages.c.external_status,
                stages.c.position,
            )
            .join(stages, workflows.c.id == stages.c.workflow_id)
            .where(workflows.c.id == workflow_id)
            .order_by(stages.c.position)
        )
        rows = (await conn.execute(query)).mappings().all()
    if not rows:
        raise ApiFailure(404, "NOT_FOUND", "Ресурс не найден")
    first = rows[0]
    value: dict[str, Any] = {
        "id": first["id"],
        "name": first["name"],
        "archived": first["archived"],
        "stages": [
            {
                "id": row["stage_id"],
                "name": row["stage_name"],
                "externalStatus": row["external_status"],
                "position": row["position"],
            }
            for row in rows
        ],
    }
    return WorkflowView.model_validate(value), etag(workflow_id, first["revision"])
