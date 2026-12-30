"""Approved 0.5 routes: partner tasks, customer inquiries and private workspace."""

from datetime import UTC, date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, Field, StrictBool, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.auth import AuthClient
from da_core.document_service import DocumentService
from da_core.errors import unavailable
from da_core.file_storage import FileStorageClient
from da_core.inquiry_domain import InquiryAction, InquiryDraft, InquiryState, InquiryText
from da_core.inquiry_service import InquiryService, project, select_inquiry, visible_orders
from da_core.material_api import bearer, result_response
from da_core.order_api import (
    Input,
    Key,
    Match,
    Page,
    PageSize,
    request_id,
    validate_key,
    validate_match,
)
from da_core.orders_domain import Actor, invalid
from da_core.partner_domain import Instructions, PartnerTaskDraft, TaskAction, TaskState, Title
from da_core.partner_service import PartnerTaskService, projection
from da_core.workspace_domain import Block, WorkspacePreferences
from da_core.workspace_service import NotificationService, PreferencesService


class PartnerTaskInput(Input):
    partnerId: UUID
    stageId: UUID | None = None
    title: Title
    instructions: Instructions = ""
    requiresMaterial: StrictBool
    deadline: AwareDatetime | None = None
    deadlineDate: date | None = None

    def domain(self) -> PartnerTaskDraft:
        try:
            return PartnerTaskDraft(
                partner_id=self.partnerId,
                stage_id=self.stageId,
                title=self.title,
                instructions=self.instructions,
                requires_material=self.requiresMaterial,
                deadline_at=self.deadline,
                deadline_date=self.deadlineDate,
            )
        except ValidationError:
            raise invalid("Некорректный срок или параметры задания") from None


class PartnerTaskPatch(Input):
    title: Title | None = None
    instructions: Instructions | None = None
    requiresMaterial: StrictBool | None = None
    deadline: AwareDatetime | None = None
    deadlineDate: date | None = None

    def changes(self) -> dict[str, Any]:
        mapping = {
            "title": "title",
            "instructions": "instructions",
            "requiresMaterial": "requires_material",
            "deadline": "deadline_at",
            "deadlineDate": "deadline_date",
        }
        return {mapping[k]: getattr(self, k) for k in self.model_fields_set}


class PartnerTaskAction(Input):
    action: TaskAction
    reason: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    resultText: Annotated[str, Field(min_length=1, max_length=10000)] | None = None
    resultLinkIds: Annotated[list[UUID], Field(max_length=100)] = Field(default_factory=list)


class PartnerResultInput(Input):
    fileId: UUID
    versionId: UUID


class InquiryActionInput(Input):
    action: InquiryAction
    text: InquiryText | None = None
    orderId: UUID | None = None


class PreferencesInput(Input):
    order: Annotated[tuple[Block, ...], Field(max_length=7)]
    collapsed: Annotated[tuple[Block, ...], Field(max_length=7)]
    sidebarCollapsed: StrictBool

    def domain(self) -> WorkspacePreferences:
        try:
            return WorkspacePreferences(
                order=self.order, collapsed=self.collapsed, sidebar_collapsed=self.sidebarCollapsed
            )
        except ValidationError:
            raise invalid("Некорректный порядок разделов") from None


class ReadInput(Input):
    read: StrictBool


def build_workspace_router(
    auth: AuthClient, engine: AsyncEngine | None, storage: FileStorageClient
) -> APIRouter:
    router = APIRouter()

    def pool() -> AsyncEngine:
        if engine is None:
            raise unavailable()
        return engine

    def clock() -> datetime:
        return datetime.now(UTC)

    def tasks() -> PartnerTaskService:
        return PartnerTaskService(pool(), clock, storage)

    def inquiries() -> InquiryService:
        return InquiryService(pool(), clock)

    def preferences() -> PreferencesService:
        return PreferencesService(pool(), clock)

    def notices() -> NotificationService:
        return NotificationService(pool(), clock)

    def results(request: Request, task: UUID) -> DocumentService:
        async def refresh(token: str) -> Actor:
            if token != bearer(request):
                from da_core.errors import forbidden

                raise forbidden()
            return await auth.actor(request, "orders.partner_tasks.execute", "order")

        return DocumentService(pool(), clock, storage, refresh, task)

    @router.get("/api/v1/partner-tasks")
    async def list_tasks(
        request: Request, page: Page = 1, page_size: PageSize = 20, state: TaskState | None = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.read", "order")
        return JSONResponse(await tasks().list_tasks(actor, None, page, page_size, state))

    @router.get("/api/v1/orders/{id}/partner-tasks")
    async def order_tasks(
        request: Request,
        id: UUID,
        page: Page = 1,
        page_size: PageSize = 20,
        state: TaskState | None = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.read", "order")
        return JSONResponse(await tasks().list_tasks(actor, id, page, page_size, state))

    @router.post("/api/v1/orders/{id}/partner-tasks")
    async def create_task(
        request: Request, id: UUID, payload: PartnerTaskInput, key: Key
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.manage", "order", internal=True)
        verified = await auth.verify_parties(
            actor, [(payload.partnerId, "partner")], permission="orders.partner_tasks.manage"
        )
        result = await tasks().create(
            actor,
            id,
            payload.domain(),
            verified[0],
            validate_key(request, key),
            request_id(request),
        )
        return JSONResponse(
            projection(actor, result), status_code=201, headers={"ETag": result.tag}
        )

    @router.get("/api/v1/orders/{id}/partner-tasks/{taskId}")
    async def get_task(request: Request, id: UUID, taskId: UUID) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.read", "order")
        result = await tasks().get(actor, id, taskId)
        return JSONResponse(projection(actor, result), headers={"ETag": result.tag})

    @router.patch("/api/v1/orders/{id}/partner-tasks/{taskId}")
    async def patch_task(
        request: Request,
        id: UUID,
        taskId: UUID,
        payload: PartnerTaskPatch,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.manage", "order", internal=True)
        result = await tasks().patch(
            actor,
            id,
            taskId,
            payload.changes(),
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        return JSONResponse(projection(actor, result), headers={"ETag": result.tag})

    @router.post("/api/v1/orders/{id}/partner-tasks/{taskId}/actions")
    async def task_action(
        request: Request,
        id: UUID,
        taskId: UUID,
        payload: PartnerTaskAction,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        staff = payload.action in ("review.complete", "review.rework", "withdraw")
        actor = await auth.actor(
            request,
            "orders.partner_tasks.manage" if staff else "orders.partner_tasks.execute",
            "order",
            internal=staff,
        )
        result = await tasks().command(
            actor,
            id,
            taskId,
            payload.action,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            reason=payload.reason,
            result_links=payload.resultLinkIds,
            result_text=payload.resultText,
        )
        return JSONResponse(projection(actor, result), headers={"ETag": result.tag})

    @router.get("/api/v1/orders/{id}/partner-tasks/{taskId}/history")
    async def task_history(
        request: Request, id: UUID, taskId: UUID, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.read", "order")
        return JSONResponse(await tasks().history(actor, id, taskId, page, page_size))

    @router.post("/api/v1/orders/{id}/partner-tasks/{taskId}/results")
    async def pin_result(
        request: Request, id: UUID, taskId: UUID, payload: PartnerResultInput, key: Key
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.execute", "order")
        await storage.configured()
        result = await results(request, taskId).attach_partner_result(
            actor,
            id,
            payload.fileId,
            payload.versionId,
            validate_key(request, key),
            request_id(request),
            bearer(request),
        )
        return result_response(actor, result, 201)

    @router.post("/api/v1/orders/{id}/partner-tasks/{taskId}/results/{linkId}/reconcile")
    async def reconcile_result(
        request: Request, id: UUID, taskId: UUID, linkId: UUID
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.partner_tasks.execute", "order")
        result = await results(request, taskId).reconcile(
            actor, id, linkId, request_id(request), bearer(request)
        )
        return result_response(actor, result)

    @router.get("/api/v1/inquiries")
    async def list_inquiries(
        request: Request,
        page: Page = 1,
        page_size: PageSize = 20,
        state: InquiryState | None = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "inquiries.read", "system")
        return JSONResponse(await inquiries().list(actor, page, page_size, state))

    @router.post("/api/v1/inquiries")
    async def create_inquiry(request: Request, payload: InquiryDraft, key: Key) -> JSONResponse:
        actor = await auth.actor(request, "inquiries.write", "system")
        result = await inquiries().create(
            actor, payload, validate_key(request, key), request_id(request)
        )
        return JSONResponse(
            project(actor, result, set()), status_code=201, headers={"ETag": result.tag}
        )

    @router.get("/api/v1/inquiries/{id}")
    async def get_inquiry(request: Request, id: UUID) -> JSONResponse:
        actor = await auth.actor(request, "inquiries.read", "system")
        result, data = await inquiries().get(actor, id)
        return JSONResponse(data, headers={"ETag": result.tag})

    @router.post("/api/v1/inquiries/{id}/actions")
    async def inquiry_action(
        request: Request, id: UUID, payload: InquiryActionInput, key: Key, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(
            request, "inquiries.write" if payload.action == "reply" else "inquiries.read", "system"
        )
        if payload.action != "reply":
            permission = (
                "inquiries.triage"
                if "inquiries.triage" in actor.permissions
                else "inquiries.manage_all"
            )
            checked = await auth.actor(request, permission, "system", internal=True)
            if checked.id != actor.id:
                from da_core.errors import forbidden

                raise forbidden()
            actor = checked

        result = await inquiries().command(
            actor,
            id,
            payload.action,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            text=payload.text,
            order_id=payload.orderId,
        )
        async with pool().connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await select_inquiry(conn, actor, id)
                data = project(actor, result, await visible_orders(conn, actor, [result]))
        return JSONResponse(data, headers={"ETag": result.tag})

    @router.get("/api/v1/inquiries/{id}/history")
    async def inquiry_history(
        request: Request, id: UUID, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "inquiries.read", "system")
        return JSONResponse(await inquiries().history(actor, id, page, page_size))

    @router.get("/api/v1/me/preferences")
    async def get_preferences(request: Request) -> JSONResponse:
        actor = await auth.actor(request, "workspace.preferences.read", "system")
        result = await preferences().get(actor)
        return JSONResponse(
            {
                "revision": result.revision,
                "data": {
                    "order": list(result.data.order),
                    "collapsed": list(result.data.collapsed),
                    "sidebarCollapsed": result.data.sidebar_collapsed,
                },
            },
            headers={"ETag": result.tag},
        )

    @router.put("/api/v1/me/preferences")
    async def put_preferences(
        request: Request, payload: PreferencesInput, if_match: Match = None
    ) -> JSONResponse:
        actor = await auth.actor(request, "workspace.preferences.write", "system")
        result = await preferences().put(actor, payload.domain(), validate_match(request, if_match))
        return JSONResponse(
            {
                "revision": result.revision,
                "data": {
                    "order": list(result.data.order),
                    "collapsed": list(result.data.collapsed),
                    "sidebarCollapsed": result.data.sidebar_collapsed,
                },
            },
            headers={"ETag": result.tag},
        )

    @router.get("/api/v1/me/notifications")
    async def list_notifications(
        request: Request,
        page: Page = 1,
        page_size: PageSize = 20,
        unread: Annotated[bool, Query()] = False,
    ) -> JSONResponse:
        actor = await auth.actor(request, "notifications.read", "system")
        return JSONResponse(
            await notices().list_notifications(actor, page, page_size, unread=unread)
        )

    @router.patch("/api/v1/me/notifications/{eventId}")
    async def mark_notification(request: Request, eventId: UUID, payload: ReadInput) -> Response:
        actor = await auth.actor(request, "notifications.write", "system")
        await notices().mark_read(actor, eventId, read=payload.read)
        return Response(status_code=204)

    return router
