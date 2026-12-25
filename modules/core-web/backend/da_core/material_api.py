"""Public A 0.4 adapters and service-only B access/protection endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field, StrictBool, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.auth import AuthClient, unauthorized
from da_core.discussions import CommentBody, CommentDraft, DiscussionService
from da_core.document_service import DocumentDraft, DocumentService, DocumentSnapshot
from da_core.errors import forbidden, unavailable
from da_core.file_storage import FileStorageClient, authorize_b_service
from da_core.materials_domain import (
    ApprovalMode,
    Audience,
    Category,
    Decision,
    DiscussionScope,
    DocumentVisibility,
    GroupName,
)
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
from da_core.orders_domain import Actor, Kind, invalid


class DocumentInput(Input):
    fileId: UUID
    versionId: UUID
    stageId: UUID | None = None
    category: Category
    group: GroupName | None = None
    required: StrictBool = False
    audiences: Annotated[list[Audience], Field(min_length=1, max_length=3)]
    partnerId: UUID | None = None
    partnerTaskId: UUID | None = None
    approvalMode: ApprovalMode = "none"

    def domain(self) -> DocumentDraft:
        return DocumentDraft(
            file_id=self.fileId,
            version_id=self.versionId,
            stage_id=self.stageId,
            category=self.category,
            group=self.group,
            required=self.required,
            visibility=visibility(self.audiences, self.partnerId, self.partnerTaskId),
            approval_mode=self.approvalMode,
        )


def visibility(
    audiences: list[Audience], partner: UUID | None, task: UUID | None = None
) -> DocumentVisibility:
    if len(set(audiences)) != len(audiences):
        raise invalid("Область доступа указана дважды")
    try:
        return DocumentVisibility(
            audiences=frozenset(audiences), partner_id=partner, partner_task_id=task
        )
    except ValidationError:
        raise invalid("Некорректная область доступа") from None


class DocumentPatchInput(Input):
    category: Category | None = None
    group: GroupName | None = None
    required: StrictBool | None = None
    audiences: Annotated[list[Audience], Field(min_length=1, max_length=3)] | None = None
    partnerId: UUID | None = None
    partnerTaskId: UUID | None = None

    def changes(self) -> dict[str, Any]:
        result = self.model_dump(
            exclude_unset=True, exclude={"audiences", "partnerId", "partnerTaskId"}
        )
        if any(result.get(k) is None for k in ("category", "required") if k in result):
            raise invalid("Недопустимое пустое значение")
        if "audiences" in self.model_fields_set:
            if self.audiences is None:
                raise invalid("Область видимости обязательна")
            result["visibility"] = visibility(self.audiences, self.partnerId, self.partnerTaskId)
        elif {"partnerId", "partnerTaskId"}.intersection(self.model_fields_set):
            raise invalid("При изменении партнёра укажите области видимости")
        return result


class VersionInput(Input):
    versionId: UUID


class ApprovalInput(Input):
    versionId: UUID
    decision: Decision
    reason: Annotated[str, Field(max_length=4000)] | None = None


class CommentInput(Input):
    text: CommentBody
    visibility: Literal["internal", "external"]
    audience: Audience | None = None
    partnerId: UUID | None = None
    partnerTaskId: UUID | None = None
    stageId: UUID | None = None
    attachmentLinkIds: Annotated[list[UUID], Field(max_length=100)] = Field(default_factory=list)

    def draft(self, actor: Actor) -> CommentDraft:
        audience = self.audience
        partner = self.partnerId
        if audience is None:
            if self.visibility == "internal":
                audience = "internal"
            elif actor.kind == "client":
                audience = "client"
            elif actor.kind == "partner":
                audience = "partner"
                partner = partner or actor.id
            else:
                raise invalid("Укажите отдельную внешнюю область")
        if (audience == "internal") != (self.visibility == "internal"):
            raise invalid("Область и видимость не совпадают")
        try:
            return CommentDraft(
                scope=DiscussionScope(
                    audience=audience,
                    partner_id=partner,
                    partner_task_id=self.partnerTaskId,
                    stage_id=self.stageId,
                ),
                text=self.text,
                attachment_ids=self.attachmentLinkIds,
            )
        except ValidationError:
            raise invalid("Некорректная область обсуждения") from None


class CommentPatchInput(Input):
    text: CommentBody | None = None
    attachmentLinkIds: Annotated[list[UUID], Field(max_length=100)] | None = None


class BusinessAccessInput(Input):
    kind: Kind
    internalRead: StrictBool
    partnerTaskRead: StrictBool = False


def bearer(request: Request) -> str:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise unauthorized()
    pieces = headers[0].split()
    if len(pieces) != 2 or pieces[0].lower() != "bearer" or len(pieces[1]) > 4096:
        raise unauthorized()
    return pieces[1]


def result_response(actor: Actor, result: DocumentSnapshot, success: int = 200) -> JSONResponse:
    return JSONResponse(
        result.projection(actor),
        status_code=202 if result.intent.state == "pending" else success,
        headers={"ETag": result.tag},
    )


def build_material_router(
    auth: AuthClient,
    engine: AsyncEngine | None,
    storage: FileStorageClient,
) -> APIRouter:
    router = APIRouter()

    def pool() -> AsyncEngine:
        if engine is None:
            raise unavailable()
        return engine

    def clock() -> datetime:
        return datetime.now(UTC)

    def discussion() -> DiscussionService:
        return DiscussionService(pool(), clock)

    def documents(request: Request) -> DocumentService:
        async def refresh(token: str) -> Actor:
            if bearer(request) != token:
                raise forbidden()
            return await auth.actor(request, "orders.documents.manage", "order", internal=True)

        return DocumentService(pool(), clock, storage, refresh)

    @router.get("/api/v1/orders/{id}/documents")
    async def list_documents(
        request: Request,
        id: UUID,
        page: Page = 1,
        page_size: PageSize = 20,
        stage_id: Annotated[UUID | None, Query(alias="stageId")] = None,
        partner_task_id: Annotated[UUID | None, Query(alias="partnerTaskId")] = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.read", "order")
        return JSONResponse(
            await documents(request).list_links(
                actor, id, page, page_size, stage_id, partner_task_id
            )
        )

    @router.post("/api/v1/orders/{id}/documents")
    async def create_document(
        request: Request, id: UUID, payload: DocumentInput, key: Key
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.manage", "order", internal=True)
        await storage.configured()
        result = await documents(request).attach(
            actor,
            id,
            payload.domain(),
            validate_key(request, key),
            request_id(request),
            bearer(request),
        )
        return result_response(actor, result, 201)

    @router.patch("/api/v1/orders/{id}/documents/{linkId}")
    async def patch_document(
        request: Request,
        id: UUID,
        linkId: UUID,
        payload: DocumentPatchInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.manage", "order", internal=True)
        result = await documents(request).patch_link(
            actor,
            id,
            linkId,
            payload.changes(),
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        return result_response(actor, result)

    @router.delete("/api/v1/orders/{id}/documents/{linkId}")
    async def delete_document(
        request: Request, id: UUID, linkId: UUID, key: Key, if_match: Match = None
    ) -> Response:
        actor = await auth.actor(request, "orders.documents.manage", "order", internal=True)
        await documents(request).retire(
            actor,
            id,
            linkId,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        return Response(status_code=204)

    @router.post("/api/v1/orders/{id}/documents/{linkId}/versions")
    async def replace_document(
        request: Request,
        id: UUID,
        linkId: UUID,
        payload: VersionInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.manage", "order", internal=True)
        await storage.configured()
        result = await documents(request).replace(
            actor,
            id,
            linkId,
            payload.versionId,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            bearer(request),
        )
        return result_response(actor, result, 201)

    @router.post("/api/v1/orders/{id}/documents/{linkId}/reconcile")
    async def reconcile_document(request: Request, id: UUID, linkId: UUID) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.manage", "order", internal=True)
        result = await documents(request).reconcile(
            actor, id, linkId, request_id(request), bearer(request)
        )
        return result_response(actor, result)

    @router.get("/api/v1/orders/{id}/documents/{linkId}/approvals")
    async def list_approvals(request: Request, id: UUID, linkId: UUID) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.read", "order")
        return JSONResponse(await documents(request).list_approvals(actor, id, linkId))

    @router.post("/api/v1/orders/{id}/documents/{linkId}/approvals")
    async def create_approval(
        request: Request,
        id: UUID,
        linkId: UUID,
        payload: ApprovalInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.documents.approve", "order")
        result = await documents(request).approve(
            actor,
            id,
            linkId,
            payload.versionId,
            payload.decision,
            payload.reason,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
        )
        return result_response(actor, result)

    @router.get("/api/v1/orders/{id}/comments")
    async def list_comments(
        request: Request,
        id: UUID,
        page: Page = 1,
        page_size: PageSize = 20,
        stage_id: Annotated[UUID | None, Query(alias="stageId")] = None,
        partner_task_id: Annotated[UUID | None, Query(alias="partnerTaskId")] = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "comments.read", "order")
        return JSONResponse(
            await discussion().list_comments(actor, id, page, page_size, stage_id, partner_task_id)
        )

    @router.post("/api/v1/orders/{id}/comments")
    async def create_comment(
        request: Request, id: UUID, payload: CommentInput, key: Key
    ) -> JSONResponse:
        actor = await auth.actor(request, "comments.write", "order")
        result = await discussion().create(
            actor, id, payload.draft(actor), validate_key(request, key), request_id(request)
        )
        return JSONResponse(result.projection(), status_code=201, headers={"ETag": result.tag})

    @router.patch("/api/v1/orders/{id}/comments/{commentId}")
    async def edit_comment(
        request: Request,
        id: UUID,
        commentId: UUID,
        payload: CommentPatchInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "comments.write", "order")
        result = await discussion().mutate(
            actor,
            id,
            commentId,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            text=payload.text,
            attachment_ids=payload.attachmentLinkIds,
        )
        return JSONResponse(result.projection(), headers={"ETag": result.tag})

    @router.delete("/api/v1/orders/{id}/comments/{commentId}")
    async def delete_comment(
        request: Request, id: UUID, commentId: UUID, key: Key, if_match: Match = None
    ) -> Response:
        actor = await auth.actor(request, "comments.write", "order")
        await discussion().mutate(
            actor,
            id,
            commentId,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            remove=True,
        )
        return Response(status_code=204)

    @router.get("/api/v1/orders/{id}/comments/{commentId}/history")
    async def comment_history(
        request: Request, id: UUID, commentId: UUID, page: Page = 1, page_size: PageSize = 20
    ) -> JSONResponse:
        actor = await auth.actor(request, "comments.read", "order")
        return JSONResponse(await discussion().history(actor, id, commentId, page, page_size))

    @router.get("/internal/v1/files/{fileId}/versions/{versionId}/protection")
    async def version_protection(request: Request, fileId: UUID, versionId: UUID) -> JSONResponse:
        authorize_b_service(request)
        return JSONResponse(
            {"protected": await documents(request).version_protected(fileId, versionId)}
        )

    @router.post("/internal/v1/orders/{id}/files/{fileId}/versions/{versionId}/access/{userId}")
    async def version_business_access(
        request: Request,
        id: UUID,
        fileId: UUID,
        versionId: UUID,
        userId: UUID,
        payload: BusinessAccessInput,
    ) -> JSONResponse:
        authorize_b_service(request)
        # B attests verified D identity and rights using its dedicated secret.
        # A checks current business membership independently; no D→A→D recursion.
        permissions = {"orders.internal.read"} if payload.internalRead else set()
        if payload.partnerTaskRead:
            permissions.add("orders.partner_tasks.read")
        actor = Actor(userId, payload.kind, frozenset(permissions))
        return JSONResponse(
            {"allowed": await documents(request).version_access(actor, id, fileId, versionId)}
        )

    return router
