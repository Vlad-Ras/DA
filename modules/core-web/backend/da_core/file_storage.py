"""Authenticated A-to-B transport for the reviewed 0.4 pin contract."""

import hmac
import os
from uuid import UUID

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, ValidationError

from da_core.document_service import FileStoragePort, UnknownPinResult
from da_core.errors import ApiFailure, forbidden
from da_core.materials_domain import DocumentIntent, PinReceipt


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    linkId: UUID
    fileId: UUID
    versionId: UUID
    size: StrictInt
    sha256: str
    ready: StrictBool
    visibility: str
    name: str

    def domain(self) -> PinReceipt:
        return PinReceipt.model_validate(
            {
                "link_id": self.linkId,
                "file_id": self.fileId,
                "version_id": self.versionId,
                "size": self.size,
                "sha256": self.sha256,
                "ready": self.ready,
                "visibility": self.visibility,
                "name": self.name,
            }
        )


def storage_unavailable() -> ApiFailure:
    return ApiFailure(503, "FILE_STORAGE_UNAVAILABLE", "Хранилище материалов недоступно")


def scoped_token(name: str) -> str | None:
    names = (
        "DA_A_TO_B_TOKEN",
        "DA_B_TO_A_TOKEN",
        "DA_A_TO_D_TOKEN",
        "DA_D_TO_A_TOKEN",
        "DA_INTERNAL_TOKEN",
    )
    token = os.getenv(name)
    if not token or any(token == os.getenv(other) for other in names if other != name):
        return None
    return token


def authorize_b_service(request: Request) -> None:
    values = request.headers.getlist("x-service-token")
    if len(values) != 1 or not values[0]:
        raise ApiFailure(401, "SERVICE_UNAUTHENTICATED", "Требуется служебная идентификация")
    expected = scoped_token("DA_B_TO_A_TOKEN")
    if expected is None:
        raise storage_unavailable()
    if not hmac.compare_digest(values[0].encode(), expected.encode()):
        raise forbidden()


class FileStorageClient(FileStoragePort):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url = os.getenv("DA_FILES_URL")
        self.token = scoped_token("DA_A_TO_B_TOKEN")
        self.transport = transport

    def client(self) -> httpx.AsyncClient:
        if not self.url or not self.token:
            raise storage_unavailable()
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
                raise storage_unavailable()
        except (ValueError, httpx.InvalidURL):
            raise storage_unavailable() from None
        return httpx.AsyncClient(
            base_url=url,
            timeout=httpx.Timeout(4),
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    async def configured(self) -> None:
        async with self.client():
            pass

    async def _request(
        self, method: str, intent: DocumentIntent, bearer: str | None = None
    ) -> PinReceipt | None:
        if not self.token:
            raise storage_unavailable()
        url = f"/internal/v1/files/{intent.file_id}/versions/{intent.version_id}/pins/{intent.id}"
        headers = {"X-Service-Token": self.token}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        try:
            async with self.client() as client:
                response = await client.request(
                    method,
                    url,
                    headers=headers,
                    json={
                        "orderId": str(intent.order_id),
                        "stageId": str(intent.stage_id) if intent.stage_id else None,
                        **(
                            {"partnerTaskId": str(intent.visibility.partner_task_id)}
                            if intent.visibility.partner_task_id
                            else {}
                        ),
                    }
                    if method == "PUT"
                    else None,
                )
        except httpx.HTTPError:
            raise UnknownPinResult() from None
        if response.status_code == 404:
            if method == "GET":
                return None
            raise ApiFailure(404, "NOT_FOUND", "Версия файла не найдена")
        if response.status_code in (401, 403):
            raise forbidden()
        if response.status_code == 409:
            raise ApiFailure(409, "FILE_NOT_READY", "Версия файла не готова")
        if response.status_code != 200:
            # Unknown or unavailable B cannot prove whether a durable pin was created.
            raise UnknownPinResult()
        try:
            return Receipt.model_validate_json(response.content).domain()
        except ValidationError:
            raise UnknownPinResult() from None

    async def pin(self, intent: DocumentIntent, bearer: str) -> PinReceipt:
        receipt = await self._request("PUT", intent, bearer)
        if receipt is None:
            raise UnknownPinResult()
        return receipt

    async def lookup_pin(self, intent: DocumentIntent) -> PinReceipt | None:
        return await self._request("GET", intent)
