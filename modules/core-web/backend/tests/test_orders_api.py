from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from da_core.app import create_app


def test_common_service_secret_cannot_prove_d(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "legacy-fixture")
    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.delenv("DA_A_TO_D_TOKEN", raising=False)
    monkeypatch.setenv("DA_D_TO_A_TOKEN", "separate-inbound-fixture")

    def never(_: httpx.Request) -> httpx.Response:
        pytest.fail("No network call with legacy common token")

    with TestClient(create_app(tmp_path, auth_transport=httpx.MockTransport(never))) as client:
        denied = client.get("/api/v1/orders", headers={"Authorization": "Bearer fixture"})
        assert denied.status_code == 503
        route = f"/internal/v1/orders/{uuid4()}/access/{uuid4()}"
        assert client.get(route).status_code == 401
        assert client.get(route, headers={"X-Service-Token": "legacy-fixture"}).status_code == 403
        assert (
            client.get(route, headers={"X-Service-Token": "separate-inbound-fixture"}).status_code
            == 503
        )


def test_number_and_workflow_assignment_are_not_client_inputs(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        headers = {"Authorization": "Bearer fixture", "Idempotency-Key": "fixture-order-001"}
        for key in ("number", "workflowId", "state"):
            result = client.post(
                "/api/v1/orders", json={"title": "Test", key: "x"}, headers=headers
            )
            assert result.status_code == 422
            result = client.patch(f"/api/v1/orders/{uuid4()}", json={key: "x"}, headers=headers)
            assert result.status_code == 422
        assert client.get("/api/v1/orders").status_code == 401
