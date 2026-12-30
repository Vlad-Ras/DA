"""D is authoritative for identities and global permissions; no local fallback."""

import asyncio
import hmac
import os
from collections.abc import Sequence
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from da_core.errors import ApiFailure, forbidden
from da_core.orders_domain import Actor, Kind, PartyKind, VerifiedParty
from da_core.rate_limit import RateLimitExceeded, RequestLimiter, is_public_a_path


class User(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    login: str
    displayName: str
    roleIds: list[UUID]
    enabled: StrictBool
    kind: Kind


class CurrentUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: User
    permissions: list[str]


class AccessResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: StrictBool
    userId: UUID


class VerifiedIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    kind: Kind
    enabled: StrictBool


def unauthorized() -> ApiFailure:
    return ApiFailure(401, "UNAUTHENTICATED", "Требуется действующая сессия")


def auth_unavailable() -> ApiFailure:
    return ApiFailure(503, "AUTH_UNAVAILABLE", "Проверка полномочий недоступна")


def dedicated_token(name: Literal["DA_A_TO_D_TOKEN", "DA_D_TO_A_TOKEN"]) -> str | None:
    token = os.getenv(name)
    other_name = "DA_D_TO_A_TOKEN" if name == "DA_A_TO_D_TOKEN" else "DA_A_TO_D_TOKEN"
    if not token or token in (
        os.getenv("DA_INTERNAL_TOKEN"),
        os.getenv(other_name),
        os.getenv("DA_A_TO_B_TOKEN"),
        os.getenv("DA_B_TO_A_TOKEN"),
    ):
        return None
    return token


def authorize_d_service(request: Request) -> None:
    headers = request.headers.getlist("x-service-token")
    if len(headers) != 1 or not headers[0]:
        raise ApiFailure(401, "SERVICE_UNAUTHENTICATED", "Требуется служебная идентификация")
    expected = dedicated_token("DA_D_TO_A_TOKEN")
    if expected is None:
        raise auth_unavailable()
    if not hmac.compare_digest(headers[0].encode(), expected.encode()):
        raise forbidden()


class AuthClient:
    """No cached permissions, no local fallback, and no client-controlled service URL."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        limiter: RequestLimiter | None = None,
    ) -> None:
        self.url = os.getenv("DA_AUTH_URL")
        self.service_token = dedicated_token("DA_A_TO_D_TOKEN")
        self.transport = transport
        self.limiter = limiter

    def service_client(self) -> httpx.AsyncClient:
        if not self.url or not self.service_token:
            raise auth_unavailable()
        try:
            url = httpx.URL(self.url)
            if (
                url.scheme not in ("http", "https")
                or not url.host
                or url.userinfo
                or url.query
                or url.fragment
                or url.path != "/"
            ):
                raise auth_unavailable()
        except (ValueError, httpx.InvalidURL):
            raise auth_unavailable() from None
        return httpx.AsyncClient(
            base_url=url,
            timeout=httpx.Timeout(3.0),
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    @property
    def service_headers(self) -> dict[str, str]:
        if not self.service_token:
            raise auth_unavailable()
        return {"X-Service-Token": self.service_token}

    async def actor(
        self,
        request: Request,
        permission: str,
        object_type: Literal["order", "workflow", "system"],
        *,
        internal: bool = False,
    ) -> Actor:
        headers = request.headers.getlist("authorization")
        if len(headers) != 1:
            raise unauthorized()
        parts = headers[0].split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 4096:
            raise unauthorized()
        try:
            authorization = {"Authorization": f"Bearer {parts[1]}"}
            async with self.service_client() as client:
                response = await client.get("/api/v1/auth/me", headers=authorization)
                if response.status_code == 401:
                    raise unauthorized()
                if response.status_code == 403:
                    raise forbidden()
                if response.status_code != 200:
                    raise auth_unavailable()
                me = CurrentUser.model_validate_json(response.content)
                actor = Actor(me.user.id, me.user.kind, frozenset(me.permissions))
                if not me.user.enabled:
                    raise forbidden()
                if self.limiter is not None and is_public_a_path(request.url.path):
                    # D verified the bearer. Do not trust an ID/IP supplied by
                    # the caller, nor charge multiple permission checks twice.
                    charged = getattr(request.state, "rate_limited_actor", None)
                    if charged is not None and charged != actor.id:
                        raise auth_unavailable()
                    if charged is None:
                        retry_after = self.limiter.actor_request(actor.id)
                        if retry_after is not None:
                            raise RateLimitExceeded(retry_after)
                        request.state.rate_limited_actor = actor.id
                actor.require(permission, internal=internal)
                # D confirms global permission; A checks object membership.
                response = await client.post(
                    "/internal/v1/auth/check",
                    headers={**authorization, **self.service_headers},
                    json={
                        "action": permission,
                        "objectType": object_type,
                        "objectId": None,
                        "orderId": None,
                    },
                )
                if response.status_code == 401:
                    raise unauthorized()
                if response.status_code == 403:
                    raise forbidden()
                if response.status_code != 200:
                    raise auth_unavailable()
                checked = AccessResult.model_validate_json(response.content)
                if checked.userId != me.user.id:
                    raise auth_unavailable()
                if not checked.allowed:
                    raise forbidden()
                return actor
        except (httpx.HTTPError, ValidationError, ValueError):
            raise auth_unavailable() from None

    async def workflow_access(
        self,
        request: Request,
        permission: Literal["workflows.write", "workflows.read"],
    ) -> UUID:
        return (await self.actor(request, permission, "workflow", internal=True)).id

    async def verify_parties(
        self,
        actor: Actor,
        claimed: Sequence[tuple[UUID, PartyKind]],
        *,
        permission: str = "orders.participants.manage",
    ) -> list[VerifiedParty]:
        if not claimed:
            return []
        actor.require(permission, internal=True)
        if len({uid for uid, _ in claimed}) != len(claimed):
            raise ApiFailure(422, "VALIDATION_ERROR", "Участник указан повторно")
        if sum(kind == "client" for _, kind in claimed) > 1:
            raise ApiFailure(422, "VALIDATION_ERROR", "Допускается один основной клиент")

        async def verify(client: httpx.AsyncClient, uid: UUID, kind: PartyKind) -> VerifiedParty:
            response = await client.get(
                f"/internal/v1/users/{uid}/identity",
                headers=self.service_headers,
            )
            if response.status_code == 404:
                raise ApiFailure(422, "UNVERIFIED_PARTICIPANT", "Участник не подтверждён")
            if response.status_code == 403:
                raise forbidden()
            if response.status_code != 200:
                raise auth_unavailable()
            identity = VerifiedIdentity.model_validate_json(response.content)
            if identity.id != uid:
                raise auth_unavailable()
            actual = "employee" if identity.kind == "administrator" else identity.kind
            if not identity.enabled or actual != kind:
                raise ApiFailure(422, "UNVERIFIED_PARTICIPANT", "Участник не подтверждён")
            return VerifiedParty(uid, kind)

        try:
            async with self.service_client() as client:
                result = []
                for i in range(0, len(claimed), 4):
                    batch = await asyncio.gather(
                        *[verify(client, uid, kind) for uid, kind in claimed[i : i + 4]],
                        return_exceptions=True,
                    )
                    for item in batch:
                        if isinstance(item, BaseException):
                            raise item
                        result.append(item)
                return result
        except (httpx.HTTPError, ValidationError, ValueError):
            raise auth_unavailable() from None
