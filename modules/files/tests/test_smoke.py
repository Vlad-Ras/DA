"""Смоук-тесты модуля B. Не требуют PostgreSQL."""
import pydantic
from fastapi.testclient import TestClient

from files.main import app
from files.schemas import Error, File, FilePage, Upload, UploadInput, Version, VersionPage


def test_app_imports():
    assert app.title == "DA Files (module B)"


def test_schemas_build():
    u = Upload(
        id="00000000-0000-0000-0000-000000000001",
        offset=0, size=10000, state="pending",
        maxChunkSize=8388608,
        expiresAt="2026-12-29T00:00:00Z",
    )
    d = u.model_dump(mode="json")
    assert d["state"] == "pending"
    assert d["maxChunkSize"] == 8388608

    e = Error(code="X", message="y", requestId="00000000-0000-0000-0000-000000000001")
    assert e.model_dump(mode="json")["code"] == "X"


def test_upload_input_rejects_small_size():
    try:
        UploadInput(
            name="x", size=100, sha256="0" * 64,
            visibility="internal", source="local",
        )
        assert False, "expected validation error"
    except pydantic.ValidationError:
        pass


def test_routes_registered():
    paths = {r.path for r in app.routes}
    expected = {
        "/api/v1/uploads",
        "/api/v1/uploads/{id}",
        "/api/v1/uploads/{id}/complete",
        "/api/v1/files",
        "/api/v1/files/{id}",
        "/api/v1/files/{id}/restore",
        "/api/v1/files/{id}/versions",
        "/api/v1/files/{id}/versions/{versionId}",
        "/api/v1/files/{id}/versions/{versionId}/download",
        "/api/v1/files/{id}/versions/{versionId}/restore",
        "/api/v1/intake",
        "/api/v1/intake/{id}",
        "/api/v1/intake/{id}/assignment",
        "/health",
    }
    missing = expected - paths
    assert not missing, f"missing routes: {missing}"


def test_health_returns_json():
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code in (200, 503)
    body = r.json()
    if r.status_code == 503:
        assert body["code"] == "SERVICE_UNAVAILABLE"
        assert "requestId" in body