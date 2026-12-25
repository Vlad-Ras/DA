"""HTTP adapter for the approved production contract 0.3."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictStr
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.auth import AuthClient
from da_core.document_service import FileStoragePort
from da_core.errors import ApiFailure, unavailable
from da_core.order_api import (
    Input,
    Key,
    Match,
    Page,
    PageSize,
    request_id,
    response,
    validate_key,
    validate_match,
)
from da_core.order_service import OrderService
from da_core.orders_domain import (
    OrderPatch,
    VerifiedParty,
    api_field_definition,
    invalid,
)
from da_core.production_domain import StageSpec, WorkflowVersion
from da_core.production_service import ProductionService, StageMutation, StageSnapshot
from da_core.production_versions import get_version, list_versions, publish_version
from da_core.workflows import PatchStageInput, WorkflowPatch, list_workflows, mutate_workflow


class VersionInput(Input):
    workflowId: UUID
    versionId: UUID


Reason = Annotated[StrictStr, Field(min_length=1, max_length=4000)]


class OrderTransitionInput(Input):
    action: Literal[
        "start", "pause", "resume", "complete", "deliver", "cancel", "reopen", "block", "unblock"
    ]
    reason: Reason | None = None
    stageId: UUID | None = None


class StageTransitionInput(Input):
    action: Literal["start", "complete", "skip", "rework"]
    reason: Reason | None = None


class AssignmentInput(Input):
    userId: UUID


class AssignmentAction(Input):
    action: Literal["accept", "refuse", "claim"]
    reason: Reason | None = None


class DeadlineInput(Input):
    deadline: StrictStr | None = None
    deadlineDate: StrictStr | None = None


class CorrectionInput(Input):
    reason: Reason
    title: Annotated[StrictStr, Field(min_length=1, max_length=256, pattern=r"\S")]


def stage_spec(spec: StageSpec, positions: dict[UUID, int]) -> dict[str, Any]:
    return {
        "id": str(spec.id),
        "name": spec.name,
        "externalStatus": spec.external_status,
        "position": spec.position,
        "required": spec.required,
        "readiness": list(spec.readiness),
        "approvalMode": spec.approval_mode,
        "dependsOnPositions": sorted(positions[d] for d in spec.dependencies),
    }


def version_view(version: WorkflowVersion) -> dict[str, Any]:
    positions = {s.id: s.position for s in version.stages}
    return {
        "id": str(version.id),
        "workflowId": str(version.workflow_id),
        "version": version.version,
        "draftRevision": version.draft_revision,
        "name": version.name,
        "publishedAt": version.published_at.isoformat().replace("+00:00", "Z"),
        "publishedBy": str(version.published_by),
        "stages": [stage_spec(s, positions) for s in version.stages],
        "fieldDefinitions": [api_field_definition(d) for d in version.field_definitions],
    }


def stage_view(
    stage: StageSnapshot, positions: dict[UUID, int], service: ProductionService
) -> dict[str, Any]:
    now = service.orders.clock()
    overdue = (
        now > stage.deadline_at
        if stage.deadline_at
        else stage.deadline_date is not None
        and now.astimezone(service.orders.timezone).date() > stage.deadline_date
    )
    return {
        **stage_spec(stage.spec(), positions),
        "state": stage.state,
        "assigneeId": str(stage.assignee_id) if stage.assignee_id else None,
        "accepted": stage.accepted,
        "deadline": stage.deadline_at.isoformat().replace("+00:00", "Z")
        if stage.deadline_at
        else None,
        "deadlineDate": stage.deadline_date.isoformat() if stage.deadline_date else None,
        "overdue": overdue and stage.state not in ("completed", "skipped"),
        "needsReview": stage.needs_review,
    }


def build_production_router(
    auth: AuthClient,
    engine: AsyncEngine | None,
    order_service: OrderService | None,
    storage: FileStoragePort | None = None,
) -> APIRouter:
    router = APIRouter()
    service = ProductionService(order_service, storage) if order_service else None

    def pool() -> AsyncEngine:
        if engine is None:
            raise unavailable()
        return engine

    def production() -> ProductionService:
        if service is None:
            raise unavailable()
        return service

    def stage_response(result: StageMutation) -> JSONResponse:
        return JSONResponse(
            stage_view(result.stage, result.positions, production()), headers={"ETag": result.tag}
        )

    @router.get("/api/v1/workflows")
    async def workflow_list(
        request: Request, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.read", "workflow", internal=True)
        return JSONResponse(await list_workflows(pool(), actor, page, page_size))

    @router.patch("/api/v1/workflows/{id}")
    async def workflow_update(
        request: Request, id: UUID, body: WorkflowPatch, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.write", "workflow", internal=True)
        result = await mutate_workflow(
            pool(),
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            patch=body,
        )
        return JSONResponse(result.view.model_dump(mode="json"), headers={"ETag": result.tag})

    @router.post("/api/v1/workflows/{id}/archive")
    async def workflow_archive(
        request: Request, id: UUID, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.write", "workflow", internal=True)
        result = await mutate_workflow(
            pool(),
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            archive=True,
        )
        return JSONResponse(result.view.model_dump(mode="json"), headers={"ETag": result.tag})

    @router.post("/api/v1/workflows/{id}/publish", status_code=201)
    async def workflow_publish(
        request: Request, id: UUID, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.write", "workflow", internal=True)
        result = await publish_version(
            pool(),
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        return JSONResponse(
            version_view(result),
            status_code=201,
            headers={
                "Location": f"/api/v1/workflows/{id}/versions/{result.id}",
                "ETag": result.tag,
            },
        )

    @router.get("/api/v1/workflows/{id}/versions")
    async def version_list(
        request: Request, id: UUID, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.read", "workflow", internal=True)
        results, total, tag = await list_versions(pool(), actor, id, page, page_size)
        return JSONResponse(
            {
                "data": [version_view(r) for r in results],
                "totalItems": total,
                "page": page,
                "pageSize": page_size,
            },
            headers={"ETag": tag},
        )

    @router.get("/api/v1/workflows/{id}/versions/{versionId}")
    async def version_get(request: Request, id: UUID, versionId: UUID) -> JSONResponse:
        actor = await auth.actor(request, "workflows.read", "workflow", internal=True)
        result = await get_version(pool(), actor, id, versionId)
        return JSONResponse(version_view(result), headers={"ETag": f'"{result.id}:1"'})

    @router.put("/api/v1/orders/{id}/workflow")
    async def apply_workflow(
        request: Request, id: UUID, body: VersionInput, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.stages.manage", "order", internal=True)
        return response(
            await production().apply_version(
                actor,
                id,
                body.workflowId,
                body.versionId,
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
            )
        )

    @router.get("/api/v1/orders/{id}/stages")
    async def list_stages(
        request: Request, id: UUID, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.internal.read", "order", internal=True)
        stages, positions, total, tag = await production().list_stages(actor, id, page, page_size)
        return JSONResponse(
            {
                "data": [stage_view(s, positions, production()) for s in stages],
                "totalItems": total,
                "page": page,
                "pageSize": page_size,
            },
            headers={"ETag": tag},
        )

    @router.put("/api/v1/orders/{id}/stages")
    async def replace_stages(
        request: Request,
        id: UUID,
        body: Annotated[list[PatchStageInput], Body(min_length=1)],
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.stages.manage", "order", internal=True)
        result = await production().replace_stages(
            actor,
            id,
            body,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        positions = {s.id: s.position for s in result.stages}
        return JSONResponse(
            [stage_view(s, positions, production()) for s in result.stages],
            headers={"ETag": result.tag},
        )

    @router.post("/api/v1/orders/{id}/stage", deprecated=True, status_code=410)
    async def legacy_stage(request: Request, id: UUID) -> JSONResponse:
        # Never a generic pointer/status write. No data or mutation is exposed.
        raise ApiFailure(410, "STAGE_TRANSITION_REQUIRED", "Используйте явное действие этапа")

    @router.post("/api/v1/orders/{id}/transitions")
    async def order_action(
        request: Request, id: UUID, body: OrderTransitionInput, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.lifecycle.manage", "order", internal=True)
        if body.action != "reopen" and body.stageId is not None:
            raise invalid("Этап допускается только при доработке")
        return response(
            await production().order_command(
                actor,
                id,
                body.action,
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
                reason=body.reason,
                stage_id=body.stageId,
            )
        )

    @router.post("/api/v1/orders/{id}/stages/{stageId}/transitions")
    async def stage_action(
        request: Request,
        id: UUID,
        stageId: UUID,
        body: StageTransitionInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        permission = (
            "orders.stages.manage" if body.action in ("skip", "rework") else "orders.stages.execute"
        )
        actor = await auth.actor(request, permission, "order", internal=True)
        return stage_response(
            await production().stage_command(
                actor,
                id,
                stageId,
                body.action,
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
                reason=body.reason,
            )
        )

    @router.put("/api/v1/orders/{id}/stages/{stageId}/assignment")
    async def assignment(
        request: Request,
        id: UUID,
        stageId: UUID,
        body: AssignmentInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.stages.assign", "order", internal=True)

        async def verify(uid: UUID) -> VerifiedParty:
            return (
                await auth.verify_parties(
                    actor, [(uid, "employee")], permission="orders.stages.assign"
                )
            )[0]

        return stage_response(
            await production().stage_command(
                actor,
                id,
                stageId,
                "assign",
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
                claimed_assignee=body.userId,
                verifier=verify,
            )
        )

    @router.post("/api/v1/orders/{id}/stages/{stageId}/assignment/actions")
    async def assignment_action(
        request: Request,
        id: UUID,
        stageId: UUID,
        body: AssignmentAction,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.stages.execute", "order", internal=True)
        return stage_response(
            await production().stage_command(
                actor,
                id,
                stageId,
                body.action,
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
                reason=body.reason,
            )
        )

    @router.patch("/api/v1/orders/{id}/stages/{stageId}/deadline")
    async def deadline(
        request: Request,
        id: UUID,
        stageId: UUID,
        body: DeadlineInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.stages.manage", "order", internal=True)
        if not body.model_fields_set:
            raise invalid("Срок не указан")
        from pydantic import ValidationError

        try:
            patch = OrderPatch.model_validate(
                {"deadline_at": body.deadline, "deadline_date": body.deadlineDate}
            )
        except ValidationError:
            raise invalid("Некорректный срок") from None
        return stage_response(
            await production().stage_command(
                actor,
                id,
                stageId,
                "deadline.update",
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
                deadline_at=patch.deadline_at,
                deadline_date=patch.deadline_date,
            )
        )

    @router.post("/api/v1/orders/{id}/corrections", status_code=201)
    async def correction(
        request: Request, id: UUID, body: CorrectionInput, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.defect.manage", "order", internal=True)
        return response(
            await production().correction(
                actor,
                id,
                body.title,
                body.reason,
                validate_key(request, key),
                validate_match(request, if_match),
                request_id(request),
            ),
            created=True,
        )

    return router
