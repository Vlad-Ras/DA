"""Version publication: one transaction and immutable persisted snapshots."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    func,
    insert,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from da_core.errors import ApiFailure, etag_check, not_found
from da_core.idempotency import reserve
from da_core.models import history, idempotency, outbox, stages, versions, workflows
from da_core.order_models import workflow_field_definitions
from da_core.orders_domain import Actor, FieldDefinition
from da_core.production_domain import StageSpec, WorkflowVersion
from da_core.workflows import etag


async def draft_stages(conn: AsyncConnection, workflow_id: UUID) -> tuple[StageSpec, ...]:
    rows = (
        (
            await conn.execute(
                select(stages)
                .where(stages.c.workflow_id == workflow_id)
                .order_by(stages.c.position)
            )
        )
        .mappings()
        .all()
    )
    result = []
    previous_id: UUID | None = None
    for row in rows:
        dependencies = row["dependencies"]
        if dependencies is None:
            dependencies = [] if previous_id is None else [previous_id]
        result.append(
            StageSpec.model_validate(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "external_status": row["external_status"],
                    "position": row["position"],
                    "required": row["required"],
                    "dependencies": dependencies,
                    "readiness": row["readiness"],
                    "approval_mode": row["approval_mode"],
                }
            )
        )
        previous_id = row["id"]
    return tuple(result)


async def publish_version(
    engine: AsyncEngine,
    actor: Actor,
    workflow_id: UUID,
    key: str,
    if_match: str | None,
    correlation_id: UUID,
) -> WorkflowVersion:
    actor.require("workflows.write", internal=True)
    async with engine.begin() as conn:
        reservation = await reserve(
            conn,
            actor,
            f"POST /api/v1/workflows/{workflow_id}/publish",
            key,
            {"if_match": if_match},
            WorkflowVersion,
        )
        row = (
            (
                await conn.execute(
                    select(workflows).where(workflows.c.id == workflow_id).with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise not_found()
        if reservation.prior is not None:
            return reservation.prior
        etag_check(if_match, etag(workflow_id, row["revision"]))
        if row["archived"]:
            raise ApiFailure(409, "WORKFLOW_ARCHIVED", "Архивный шаблон нельзя публиковать")
        version = await conn.scalar(
            select(func.coalesce(func.max(versions.c.version), 0)).where(
                versions.c.workflow_id == workflow_id
            )
        )
        # The template row lock serializes all publication and draft writes.
        stage_specs = await draft_stages(conn, workflow_id)
        definitions = (
            await conn.execute(
                select(workflow_field_definitions.c.definition)
                .where(workflow_field_definitions.c.workflow_id == workflow_id)
                .order_by(workflow_field_definitions.c.position, workflow_field_definitions.c.id)
            )
        ).scalars()
        now = datetime.now(UTC)
        result = WorkflowVersion(
            id=uuid4(),
            workflow_id=workflow_id,
            version=int(version or 0) + 1,
            draft_revision=row["revision"],
            name=row["name"],
            published_at=now,
            published_by=actor.id,
            stages=stage_specs,
            field_definitions=tuple(FieldDefinition.model_validate(d) for d in definitions),
        )
        snapshot = result.model_dump(mode="json")
        await conn.execute(
            insert(versions).values(
                id=result.id,
                workflow_id=workflow_id,
                version=result.version,
                draft_revision=result.draft_revision,
                snapshot=snapshot,
            )
        )
        await conn.execute(
            update(workflows)
            .where(workflows.c.id == workflow_id)
            .values(
                revision=row["revision"] + 1,
                updated_at=now,
            )
        )
        action = "workflow.publish"
        await conn.execute(
            insert(history).values(
                id=uuid4(),
                workflow_id=workflow_id,
                actor_id=actor.id,
                action=action,
                occurred_at=now,
                correlation_id=correlation_id,
                snapshot=snapshot,
            )
        )
        await conn.execute(
            insert(outbox).values(
                event_id=uuid4(),
                actor_id=actor.id,
                object_type="workflow",
                object_id=workflow_id,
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


async def get_version(
    engine: AsyncEngine, actor: Actor, workflow_id: UUID, version_id: UUID
) -> WorkflowVersion:
    actor.require("workflows.read", internal=True)
    async with engine.connect() as conn:
        snapshot = await conn.scalar(
            select(versions.c.snapshot).where(
                versions.c.workflow_id == workflow_id,
                versions.c.id == version_id,
            )
        )
    if snapshot is None:
        raise not_found()
    return WorkflowVersion.model_validate(snapshot)


async def list_versions(
    engine: AsyncEngine,
    actor: Actor,
    workflow_id: UUID,
    page: int,
    page_size: int,
) -> tuple[list[WorkflowVersion], int, str]:
    actor.require("workflows.read", internal=True)
    if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
        raise ApiFailure(422, "VALIDATION_ERROR", "Некорректная страница")
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            revision = await conn.scalar(
                select(workflows.c.revision).where(workflows.c.id == workflow_id)
            )
            if revision is None:
                raise not_found()
            total = await conn.scalar(
                select(func.count())
                .select_from(versions)
                .where(versions.c.workflow_id == workflow_id)
            )
            values = (
                (
                    await conn.execute(
                        select(versions.c.snapshot)
                        .where(versions.c.workflow_id == workflow_id)
                        .order_by(versions.c.version.desc())
                        .offset((page - 1) * page_size)
                        .limit(page_size)
                    )
                )
                .scalars()
                .all()
            )
    return (
        [WorkflowVersion.model_validate(x) for x in values],
        int(total or 0),
        etag(workflow_id, revision),
    )
