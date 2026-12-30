"""Contract transport tests: no live B calls, fixture only."""

import asyncio
from uuid import uuid4

import httpx
import pytest

from da_core.document_service import UnknownPinResult
from da_core.errors import ApiFailure
from da_core.file_storage import FileStorageClient
from da_core.materials_domain import DocumentIntent, DocumentVisibility


def test_scoped_pin_contract_and_lost_reply(monkeypatch) -> None:
    monkeypatch.setenv("DA_FILES_URL", "http://files:8080")
    monkeypatch.setenv("DA_A_TO_B_TOKEN", "fixture-ab-only")
    monkeypatch.setenv("DA_B_TO_A_TOKEN", "fixture-ba-only")
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "fixture-shared")
    intent = DocumentIntent(
        id=uuid4(),
        order_id=uuid4(),
        file_id=uuid4(),
        version_id=uuid4(),
        category="working",
        visibility=DocumentVisibility(audiences={"internal"}),
    )
    calls = []

    def response(request):
        assert request.headers["X-Service-Token"] == "fixture-ab-only"
        assert (
            request.url.path
            == f"/internal/v1/files/{intent.file_id}/versions/{intent.version_id}/pins/{intent.id}"
        )
        calls.append(request.method)
        if request.method == "PUT":
            assert request.headers["Authorization"] == "Bearer ephemeral-fixture"
            assert str(intent.order_id) in request.content.decode()
            raise httpx.ReadTimeout("fixture lost response")
        assert "Authorization" not in request.headers
        return httpx.Response(
            200,
            json={
                "linkId": str(intent.id),
                "fileId": str(intent.file_id),
                "versionId": str(intent.version_id),
                "size": 5000,
                "sha256": "a" * 64,
                "ready": True,
                "visibility": "internal",
                "name": "fixture.pdf",
            },
        )

    storage = FileStorageClient(httpx.MockTransport(response))

    async def scenario():
        with pytest.raises(UnknownPinResult):
            await storage.pin(intent, "ephemeral-fixture")
        receipt = await storage.lookup_pin(intent)
        assert receipt is not None and receipt.link_id == intent.id
        assert calls == ["PUT", "GET"]

    asyncio.run(scenario())
    monkeypatch.setenv("DA_A_TO_B_TOKEN", "fixture-shared")
    with pytest.raises(ApiFailure) as error:
        asyncio.run(FileStorageClient().configured())
    assert error.value.status == 503
