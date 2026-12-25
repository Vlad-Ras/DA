from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient

from da_core.app import create_app

USER = str(uuid4())
KEY = "unique-create-key-001"
BODY = {
    "name": "Печать",
    "stages": [{"name": "Подготовка", "externalStatus": "В работе", "position": 0}],
}


def test_workflow_requires_bearer(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        result = client.post("/api/v1/workflows", json=BODY, headers={"Idempotency-Key": KEY})
    assert result.status_code == 401
    assert result.headers["www-authenticate"] == "Bearer"
    assert UUID(result.json()["requestId"])


def test_auth_unconfigured_fails_closed(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        result = client.post(
            "/api/v1/workflows",
            json=BODY,
            headers={"Authorization": "Bearer test", "Idempotency-Key": KEY},
        )
    assert result.status_code == 503
    assert result.json()["code"] == "AUTH_UNAVAILABLE"


def test_d_refusal_never_reaches_database(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "fixture-service-token-not-production")

    def d(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/auth/me"
        assert request.headers["Authorization"] == "Bearer test"
        return httpx.Response(
            200,
            json={
                "user": {
                    "id": USER,
                    "enabled": True,
                    "kind": "partner",
                    "login": "fixture",
                    "displayName": "Fixture",
                    "roleIds": [],
                },
                "permissions": ["workflows.write"],
            },
        )

    with TestClient(create_app(tmp_path, auth_transport=httpx.MockTransport(d))) as client:
        result = client.post(
            "/api/v1/workflows",
            json=BODY,
            headers={"Authorization": "Bearer test", "Idempotency-Key": KEY},
        )
    assert result.status_code == 403
    assert result.json()["code"] == "FORBIDDEN"


def test_invalid_request_is_safe_error(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        result = client.post(
            "/api/v1/workflows",
            json={"name": "x", "stages": [], "secret": "never-reflect-me"},
            headers={"Authorization": "Bearer test", "Idempotency-Key": KEY},
        )
    assert result.status_code == 422
    assert result.json()["code"] == "VALIDATION_ERROR"
    assert "never-reflect-me" not in result.text
    assert result.headers["x-request-id"] == result.json()["requestId"]


def test_duplicate_stage_positions_rejected(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        response = client.post(
            "/api/v1/workflows",
            json={**BODY, "stages": BODY["stages"] * 2},
            headers={"Authorization": "Bearer test", "Idempotency-Key": KEY},
        )
        assert response.status_code == 422


def test_auth_service_outage_does_not_authorize(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "fixture-service-token-not-production")

    def d(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("fixture failure, no secret", request=request)

    with TestClient(create_app(tmp_path, auth_transport=httpx.MockTransport(d))) as client:
        response = client.post(
            "/api/v1/workflows",
            json=BODY,
            headers={"Authorization": "Bearer test", "Idempotency-Key": KEY},
        )
        assert response.status_code == 503
        assert response.json()["code"] == "AUTH_UNAVAILABLE"
        assert "fixture failure" not in response.text


def test_wrong_role_refused_by_database_config(monkeypatch) -> None:
    from da_core.db import database_url

    monkeypatch.setenv("DA_DB_HOST", "db")
    monkeypatch.setenv("DA_DB_NAME", "da")
    monkeypatch.setenv("DA_DB_SCHEMA", "da_core")
    monkeypatch.setenv("DA_DB_PASSWORD", "fixture-only")
    monkeypatch.setenv("DA_DB_USER", "da_admin")
    assert database_url() is None
    assert database_url(migration=True) is None
    monkeypatch.setenv("DA_DB_USER", "da_core_migrate")
    assert database_url() is None
    assert database_url(migration=True) is not None
