from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient

from da_core.app import create_app


def built_web(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html lang='ru'>DA</html>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log('DA')", encoding="utf-8")
    return tmp_path


def test_health_and_root(tmp_path: Path) -> None:
    client = TestClient(create_app(built_web(tmp_path)))
    assert client.get("/live").status_code == 200
    assert client.get("/health").status_code == 503
    assert client.get("/health").json()["code"] == "DB_UNAVAILABLE"
    assert "DA" in client.get("/").text
    assert client.get("/assets/app.js").status_code == 200


def test_missing_web_is_not_ready(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path))
    assert client.get("/live").status_code == 200
    assert client.get("/health").status_code == 503
    assert client.get("/").status_code == 503


def test_no_fabricated_business_api(tmp_path: Path) -> None:
    client = TestClient(create_app(built_web(tmp_path)))
    assert client.get("/api/v1/orders").status_code == 401
    assert (
        client.get("/api/v1/orders/00000000-0000-0000-0000-000000000001/comments").status_code
        == 401
    )
    for path in (
        "/internal/v1/auth/check",
        "/openapi.json",
        "/docs",
        "/api/v1/orders/00000000-0000-0000-0000-000000000001/nonexistent",
    ):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"
        assert UUID(response.json()["requestId"])
        assert response.headers["x-request-id"] == response.json()["requestId"]


def test_security_headers(tmp_path: Path) -> None:
    client = TestClient(create_app(built_web(tmp_path)))
    response = client.get("/")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-robots-tag"] == "noindex, nofollow, noarchive"
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
