"""Manage typed definitions on workflow drafts. Version publication belongs to M3."""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from da_core.errors import ApiFailure, etag_check, not_found
from da_core.idempotency import reserve
from da_core.models import history, idempotency, outbox, workflows
from da_core.order_models import workflow_field_definitions
from da_core.orders_domain import (
    Actor,
    FieldDefinition,
    canonical_fields,
    filter_value,
    invalid,
    validate_values,
)


class TemplateFields(BaseModel):
    workflow_id: UUID
    revision: int
    definitions: list[FieldDefinition]

    @property
    def tag(self) -> str:
        return f'"{self.workflow_id}:{self.revision}"'


async def _load(conn: AsyncConnection, workflow_id: UUID, revision: int) -> TemplateFields:
    rows = (
        await conn.execute(
            select(workflow_field_definitions.c.definition)
            .where(workflow_field_definitions.c.workflow_id == workflow_id)
            .order_by(workflow_field_definitions.c.position, workflow_field_definitions.c.id)
        )
    ).scalars()
    return TemplateFields(
        workflow_id=workflow_id,
        revision=revision,
        definitions=[FieldDefinition.model_validate(row) for row in rows],
    )


async def read_template_fields(
    engine: AsyncEngine, actor: Actor, workflow_id: UUID
) -> TemplateFields:
    actor.require("workflows.read", internal=True)
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            revision = await conn.scalar(
                select(workflows.c.revision).where(workflows.c.id == workflow_id)
            )
            if revision is None:
                raise not_found()
            return await _load(conn, workflow_id, revision)


async def replace_template_fields(
    engine: AsyncEngine,
    actor: Actor,
    workflow_id: UUID,
    key: str,
    if_match: str | None,
    definitions: Sequence[FieldDefinition],
    correlation_id: UUID,
    *,
    explicit_ids: frozenset[UUID] = frozenset(),
) -> TemplateFields:
    actor.require("workflows.write", internal=True)
    if any(d.template_definition_id is not None for d in definitions):
        raise invalid("Определение шаблона не является снимком другого поля")
    validate_values(definitions, {}, require_required=False)
    payload = {
        "if_match": if_match,
        "definitions": canonical_fields(definitions),
        "explicit_ids": sorted(str(i) for i in explicit_ids),
    }
    async with engine.begin() as conn:
        if await conn.scalar(select(workflows.c.id).where(workflows.c.id == workflow_id)) is None:
            raise not_found()
        reservation = await reserve(
            conn,
            actor,
            f"PUT /api/v1/workflows/{workflow_id}/field-definitions",
            key,
            payload,
            TemplateFields,
        )
        row = (
            (
                await conn.execute(
                    select(workflows).where(workflows.c.id == workflow_id).with_for_update()
                )
            )
            .mappings()
            .one()
        )
        if reservation.prior is not None:
            return reservation.prior
        previous = await _load(conn, workflow_id, row["revision"])
        etag_check(if_match, previous.tag)
        if explicit_ids - {d.id for d in previous.definitions}:
            raise invalid("Неизвестное поле шаблона")
        if row["archived"]:
            raise ApiFailure(409, "WORKFLOW_ARCHIVED", "Архивный шаблон нельзя редактировать")
        await conn.execute(
            delete(workflow_field_definitions).where(
                workflow_field_definitions.c.workflow_id == workflow_id
            )
        )
        if definitions:
            await conn.execute(
                insert(workflow_field_definitions),
                [
                    {
                        "workflow_id": workflow_id,
                        "id": d.id,
                        "position": i,
                        "definition": filter_value(d),
                    }
                    for i, d in enumerate(definitions)
                ],
            )
        revision = previous.revision + 1
        now = datetime.now(UTC)
        await conn.execute(
            update(workflows)
            .where(
                workflows.c.id == workflow_id,
                workflows.c.revision == previous.revision,
            )
            .values(revision=revision, updated_at=now)
        )
        result = await _load(conn, workflow_id, revision)
        snapshot = result.model_dump(mode="json")
        action = "workflow.fields.update"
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


def snapshot_definitions(definitions: Sequence[FieldDefinition]) -> list[FieldDefinition]:
    """Used by the future published-version application, never link a mutable draft."""
    return [
        d.model_copy(update={"id": uuid4(), "template_definition_id": d.id}) for d in definitions
    ]
