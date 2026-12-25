"""HTTP adapter for the agreed DA 0.2 order contract."""

import hashlib
from collections.abc import Sequence
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.auth import AuthClient, authorize_d_service
from da_core.errors import ApiFailure, unavailable
from da_core.order_service import OrderResult, OrderService
from da_core.orders_domain import (
    Actor,
    CopyField,
    CopySelection,
    FieldDefinition,
    FieldKind,
    NumberPolicy,
    OrderDraft,
    OrderPatch,
    OrderSearch,
    PartyKind,
    Scalar,
    Visibility,
    api_field_definition,
    invalid,
)
from da_core.template_fields import read_template_fields, replace_template_fields

Key = Annotated[str, Header(alias="Idempotency-Key", min_length=16, max_length=128)]
Match = Annotated[str | None, Header(alias="If-Match")]
Page = Annotated[int, Query(ge=1, le=2**63 - 1)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParticipantInput(Input):
    userId: UUID
    kind: PartyKind


class FieldInput(Input):
    id: UUID | None = None
    name: StrictStr
    kind: FieldKind
    required: StrictBool
    visibleTo: list[Visibility] = Field(min_length=1)
    choices: list[StrictStr] = Field(default_factory=list)


class CharacteristicInput(Input):
    definition: FieldInput
    value: StrictStr | StrictInt | StrictBool | None = None


class OrderInput(Input):
    title: StrictStr
    description: StrictStr = ""
    source: StrictStr = ""
    clientId: UUID | None = None
    partnerIds: list[UUID] = Field(default_factory=list)
    assigneeIds: list[UUID] = Field(default_factory=list)
    deadline: StrictStr | None = None
    deadlineDate: StrictStr | None = None
    characteristics: list[CharacteristicInput] = Field(default_factory=list)
    confirmRequired: StrictBool = False


class OrderPatchInput(Input):
    title: StrictStr | None = None
    description: StrictStr | None = None
    source: StrictStr | None = None
    deadline: StrictStr | None = None
    deadlineDate: StrictStr | None = None
    characteristics: list[CharacteristicInput] | None = None
    confirmRequired: StrictBool = False


class CopyInput(Input):
    fields: list[CopyField]
    title: StrictStr | None = None


def request_id(request: Request) -> UUID:
    return UUID(request.state.request_id)


def validate_key(request: Request, key: str) -> str:
    if len(request.headers.getlist("idempotency-key")) != 1 or not key.strip():
        raise invalid("Некорректный ключ операции")
    return key


def validate_match(request: Request, value: str | None) -> str | None:
    if len(request.headers.getlist("if-match")) > 1:
        raise invalid("Некорректный If-Match")
    return value


def field_models(
    actor: Actor,
    operation: str,
    key: str,
    incoming: Sequence[FieldInput],
    *,
    allow_existing: bool,
) -> tuple[list[FieldDefinition], frozenset[UUID]]:
    result = []
    explicit = set()
    secret_digest = hashlib.sha256(key.encode()).hexdigest()
    for i, item in enumerate(incoming):
        if len(set(item.visibleTo)) != len(item.visibleTo):
            raise invalid("Повтор области видимости")
        if "id" in item.model_fields_set and item.id is None:
            raise invalid("UUID поля не может быть null")
        if item.id is not None:
            if not allow_existing:
                raise invalid("UUID нового поля назначает сервер")
            field_id = item.id
            explicit.add(field_id)
        else:
            # Retry of an identical body must not assign a different field ID.
            field_id = uuid5(NAMESPACE_URL, f"da:field:{actor.id}:{operation}:{secret_digest}:{i}")
        try:
            result.append(
                FieldDefinition(
                    id=field_id,
                    name=item.name,
                    kind=item.kind,
                    required=item.required,
                    visible_to=set(item.visibleTo),
                    choices=item.choices,
                )
            )
        except ValidationError:
            raise invalid("Некорректное определение характеристики") from None
    if len({d.id for d in result}) != len(result):
        raise invalid("Повтор UUID характеристики")
    return result, frozenset(explicit)


def characteristics(
    actor: Actor,
    operation: str,
    key: str,
    incoming: list[CharacteristicInput],
    *,
    allow_existing: bool,
) -> tuple[list[FieldDefinition], dict[UUID, Scalar], frozenset[UUID]]:
    definitions, explicit = field_models(
        actor,
        operation,
        key,
        [i.definition for i in incoming],
        allow_existing=allow_existing,
    )
    values = {
        d.id: item.value
        for d, item in zip(definitions, incoming, strict=True)
        if "value" in item.model_fields_set
    }
    return definitions, values, explicit


def policy_tag(revision: int) -> str:
    return f'"order-numbering:{revision}"'


def parse_policy_tag(if_match: str | None) -> int:
    if if_match is None:
        raise ApiFailure(428, "PRECONDITION_REQUIRED", "Требуется If-Match")
    if not if_match.startswith('"order-numbering:') or not if_match.endswith('"'):
        raise ApiFailure(412, "STALE_VERSION", "Устаревшая версия настроек")
    try:
        revision = int(if_match[len('"order-numbering:') : -1])
    except ValueError:
        raise ApiFailure(412, "STALE_VERSION", "Устаревшая версия настроек") from None
    if revision < 1 or revision > 2**63 - 1 or policy_tag(revision) != if_match:
        raise ApiFailure(412, "STALE_VERSION", "Устаревшая версия настроек")
    return revision


def response(result: OrderResult, *, created: bool = False) -> JSONResponse:
    headers = {"ETag": result.etag}
    if created:
        headers["Location"] = f"/api/v1/orders/{result.data['id']}"
    return JSONResponse(content=result.data, status_code=201 if created else 200, headers=headers)


def build_router(
    auth: AuthClient,
    engine: AsyncEngine | None,
    orders: OrderService | None,
) -> APIRouter:
    router = APIRouter()

    def service() -> OrderService:
        if orders is None:
            raise unavailable()
        return orders

    def pool() -> AsyncEngine:
        if engine is None:
            raise unavailable()
        return engine

    @router.get("/api/v1/orders/numbering-settings")
    async def get_policy(request: Request) -> JSONResponse:
        actor = await auth.actor(request, "orders.numbering.manage", "system", internal=True)
        policy, revision = await service().read_number_policy(actor)
        return JSONResponse(policy.model_dump(mode="json"), headers={"ETag": policy_tag(revision)})

    @router.patch("/api/v1/orders/numbering-settings")
    async def update_policy(
        request: Request,
        policy: NumberPolicy,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.numbering.manage", "system", internal=True)
        if policy.model_fields_set != set(NumberPolicy.model_fields):
            raise invalid("Требуются все параметры нумерации")
        revision = await service().configure_numbering(
            actor,
            policy,
            parse_policy_tag(validate_match(request, if_match)),
            request_id(request),
            key=validate_key(request, key),
        )
        return JSONResponse(policy.model_dump(mode="json"), headers={"ETag": policy_tag(revision)})

    @router.post("/api/v1/orders", status_code=201)
    async def create(request: Request, body: OrderInput, key: Key) -> JSONResponse:
        actor = await auth.actor(request, "orders.write", "order", internal=True)
        key = validate_key(request, key)
        try:
            draft = OrderDraft.model_validate(
                {
                    "title": body.title,
                    "description": body.description,
                    "source": body.source,
                    "deadline_at": body.deadline,
                    "deadline_date": body.deadlineDate,
                }
            )
        except ValidationError:
            raise invalid("Некорректные данные заказа") from None
        defs, vals, _ = characteristics(
            actor, "create", key, body.characteristics, allow_existing=False
        )
        claims: list[tuple[UUID, PartyKind]] = []
        if body.clientId is not None:
            claims.append((body.clientId, "client"))
        claims.extend((uid, "partner") for uid in body.partnerIds)
        claims.extend((uid, "employee") for uid in body.assigneeIds)
        result = await service().create(
            actor,
            key,
            draft,
            request_id(request),
            definitions=defs,
            values=vals,
            claimed_parties=claims,
            verifier=lambda c: auth.verify_parties(actor, c),
            confirm_required=body.confirmRequired,
        )
        return response(result, created=True)

    @router.get("/api/v1/orders")
    async def list_orders(
        request: Request,
        q: Annotated[str | None, Query(max_length=256)] = None,
        assignee_id: Annotated[UUID | None, Query(alias="assigneeId")] = None,
        client_id: Annotated[UUID | None, Query(alias="clientId")] = None,
        partner_id: Annotated[UUID | None, Query(alias="partnerId")] = None,
        participant_id: Annotated[UUID | None, Query(alias="participantId")] = None,
        stage_id: Annotated[UUID | None, Query(alias="stageId")] = None,
        archived: bool = False,
        sort_by: Annotated[
            Literal["number", "createdAt", "updatedAt", "deadline"], Query(alias="sortBy")
        ] = "number",
        sort_order: Annotated[Literal["asc", "desc"], Query(alias="sortOrder")] = "asc",
        page: Page = 1,
        page_size: PageSize = 20,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.read", "order")
        try:
            query = OrderSearch(
                q=q,
                assignee_id=assignee_id,
                client_id=client_id,
                partner_id=partner_id,
                participant_id=participant_id,
                stage_id=stage_id,
                archived=archived,
                sort_by=sort_by,
                sort_order=sort_order,
                page=page,
                page_size=page_size,
            )
        except ValidationError:
            raise invalid("Некорректные фильтры") from None
        return JSONResponse(await service().list(actor, query))

    @router.get("/api/v1/orders/{id}")
    async def get_order(request: Request, id: UUID) -> JSONResponse:
        actor = await auth.actor(request, "orders.read", "order")
        return response(await service().get(actor, id))

    @router.patch("/api/v1/orders/{id}")
    async def patch_order(
        request: Request,
        id: UUID,
        body: OrderPatchInput,
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.write", "order", internal=True)
        key = validate_key(request, key)
        raw = body.model_dump(exclude_unset=True, exclude={"characteristics", "confirmRequired"})
        if "deadline" in raw:
            raw["deadline_at"] = raw.pop("deadline")
        if "deadlineDate" in raw:
            raw["deadline_date"] = raw.pop("deadlineDate")
        try:
            patch = OrderPatch.model_validate(raw)
        except ValidationError:
            raise invalid("Некорректные данные заказа") from None
        defs = None
        vals = None
        explicit = frozenset[UUID]()
        if "characteristics" in body.model_fields_set:
            if body.characteristics is None:
                raise invalid("Характеристики должны быть списком")
            defs, vals, explicit = characteristics(
                actor, f"patch:{id}", key, body.characteristics, allow_existing=True
            )
        return response(
            await service().patch(
                actor,
                id,
                key,
                validate_match(request, if_match),
                patch,
                request_id(request),
                definitions=defs,
                values=vals,
                explicit_field_ids=explicit,
                confirm_required=body.confirmRequired,
            )
        )

    @router.post("/api/v1/orders/{id}/copy", status_code=201)
    async def copy_order(request: Request, id: UUID, body: CopyInput, key: Key) -> JSONResponse:
        actor = await auth.actor(request, "orders.write", "order", internal=True)
        if len(set(body.fields)) != len(body.fields):
            raise invalid("Повтор копируемого поля")
        try:
            selected = CopySelection(fields=set(body.fields), title=body.title)
        except ValidationError:
            raise invalid("Некорректный набор копируемых полей") from None
        result = await service().copy(
            actor,
            id,
            validate_key(request, key),
            selected,
            request_id(request),
            verifier=lambda c: auth.verify_parties(actor, c),
        )
        return response(result, created=True)

    @router.post("/api/v1/orders/{id}/archive")
    async def archive(request: Request, id: UUID, key: Key, if_match: Match = None) -> JSONResponse:
        actor = await auth.actor(request, "orders.archive", "order", internal=True)
        result = await service().lifecycle(
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            remove=False,
        )
        if result is None:
            raise ApiFailure(500, "INTERNAL_ERROR", "Внутренняя ошибка")
        return response(result)

    @router.delete("/api/v1/orders/{id}", status_code=204)
    async def delete_order(
        request: Request, id: UUID, key: Key, if_match: Match = None
    ) -> Response:
        actor = await auth.actor(request, "orders.delete", "order", internal=True)
        await service().lifecycle(
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            request_id(request),
            remove=True,
        )
        return Response(status_code=204)

    @router.get("/api/v1/orders/{id}/participants")
    async def list_participants(
        request: Request,
        id: UUID,
        page: Page = 1,
        page_size: PageSize = 20,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.participants.manage", "order", internal=True)
        result = await service().participants(actor, id)
        values = result.data["participants"]
        offset = (page - 1) * page_size
        return JSONResponse(
            {
                "data": values[offset : offset + page_size],
                "totalItems": len(values),
                "page": page,
                "pageSize": page_size,
            },
            headers={"ETag": result.etag},
        )

    @router.put("/api/v1/orders/{id}/participants")
    async def replace_participants(
        request: Request,
        id: UUID,
        body: list[ParticipantInput],
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.participants.manage", "order", internal=True)
        result = await service().patch(
            actor,
            id,
            validate_key(request, key),
            validate_match(request, if_match),
            OrderPatch(),
            request_id(request),
            claimed_parties=[(item.userId, item.kind) for item in body],
            verifier=lambda c: auth.verify_parties(actor, c),
            membership_only=True,
        )
        return JSONResponse(result.data["participants"], headers={"ETag": result.etag})

    @router.get("/api/v1/orders/{id}/history")
    async def list_history(
        request: Request,
        id: UUID,
        page: Page = 1,
        page_size: PageSize = 20,
    ) -> JSONResponse:
        actor = await auth.actor(request, "orders.history.read", "order", internal=True)
        return JSONResponse(await service().history(actor, id, page, page_size))

    @router.get("/api/v1/workflows/{id}/field-definitions")
    async def get_definitions(request: Request, id: UUID) -> JSONResponse:
        actor = await auth.actor(request, "workflows.read", "workflow", internal=True)
        result = await read_template_fields(pool(), actor, id)
        return JSONResponse(
            {
                "workflowId": str(id),
                "definitions": [api_field_definition(d) for d in result.definitions],
            },
            headers={"ETag": result.tag},
        )

    @router.put("/api/v1/workflows/{id}/field-definitions")
    async def replace_definitions(
        request: Request,
        id: UUID,
        body: list[FieldInput],
        key: Key,
        if_match: Match = None,
    ) -> JSONResponse:
        actor = await auth.actor(request, "workflows.write", "workflow", internal=True)
        key = validate_key(request, key)
        defs, explicit = field_models(actor, f"workflow:{id}", key, body, allow_existing=True)
        result = await replace_template_fields(
            pool(),
            actor,
            id,
            key,
            validate_match(request, if_match),
            defs,
            request_id(request),
            explicit_ids=explicit,
        )
        return JSONResponse(
            {
                "workflowId": str(id),
                "definitions": [api_field_definition(d) for d in result.definitions],
            },
            headers={"ETag": result.tag},
        )

    @router.get("/internal/v1/orders/{id}/access/{userId}")
    async def membership(request: Request, id: UUID, userId: UUID) -> JSONResponse:
        authorize_d_service(request)
        return JSONResponse(await service().membership_for_trusted_service(id, userId))

    return router
