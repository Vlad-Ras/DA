import os
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from da_core.errors import ApiFailure, forbidden


class User(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    login: str
    displayName: str
    roleIds: list[UUID]
    enabled: StrictBool
    kind: Literal["administrator", "employee", "client", "partner"]


class CurrentUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: User
    permissions: list[str]


class AccessResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: StrictBool
    userId: UUID


def unauthorized() -> ApiFailure:
    return ApiFailure(401, "UNAUTHENTICATED", "Требуется действующая сессия")


def auth_unavailable() -> ApiFailure:
    return ApiFailure(503, "AUTH_UNAVAILABLE", "Проверка полномочий недоступна")


class AuthClient:
    """No cached permissions, no local fallback, and no client-controlled service URL."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url = os.getenv("DA_AUTH_URL")
        self.service_token = os.getenv("DA_INTERNAL_TOKEN")
        self.transport = transport

    async def workflow_access(
        self, request: Request, permission: Literal["workflows.write", "workflows.read"]
    ) -> UUID:
        headers = request.headers.getlist("authorization")
        if len(headers) != 1:
            raise unauthorized()
        parts = headers[0].split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 4096:
            raise unauthorized()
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
            authorization = {"Authorization": f"Bearer {parts[1]}"}
            async with httpx.AsyncClient(
                base_url=url,
                timeout=httpx.Timeout(3.0),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = await client.get("/api/v1/auth/me", headers=authorization)
                if response.status_code == 401:
                    raise unauthorized()
                if response.status_code == 403:
                    raise forbidden()
                if response.status_code != 200:
                    raise auth_unavailable()
                me = CurrentUser.model_validate_json(response.content)
                if (
                    not me.user.enabled
                    or me.user.kind not in ("administrator", "employee")
                    or permission not in me.permissions
                ):
                    raise forbidden()
                # Workflows are global internal resources, not scoped to an order.
                response = await client.post(
                    "/internal/v1/auth/check",
                    headers={**authorization, "X-Service-Token": self.service_token},
                    json={
                        "action": permission,
                        "objectType": "workflow",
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
                return checked.userId
        except (httpx.HTTPError, ValidationError, ValueError):
            raise auth_unavailable() from None
