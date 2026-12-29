"""Авторизация через D /internal/v1/auth/check (B-10).

Два уровня:
  1. Middleware: аутентификация (Bearer) + общее permission по (method, path).
     orderId — из query, если передан.
  2. ensure_order_access(): для конкретного файла/заказа — membership через D
     с orderId из БД. Вызывается в эндпоинтах после загрузки объекта.
"""
from __future__ import annotations

import re
from uuid import UUID, uuid4

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

from files.config import settings

UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# (method, regex, permission, object_type)
ROUTES: list[tuple[str, re.Pattern[str], str, str]] = [
    ("POST",   re.compile(r"^/api/v1/uploads$"), "files.upload", "upload"),
    ("GET",    re.compile(rf"^/api/v1/uploads/(?P<id>{UUID_RE})$"), "files.upload", "upload"),
    ("PATCH",  re.compile(rf"^/api/v1/uploads/(?P<id>{UUID_RE})$"), "files.upload", "upload"),
    ("DELETE", re.compile(rf"^/api/v1/uploads/(?P<id>{UUID_RE})$"), "files.upload", "upload"),
    ("POST",   re.compile(rf"^/api/v1/uploads/(?P<id>{UUID_RE})/complete$"), "files.upload", "upload"),
    ("GET",    re.compile(r"^/api/v1/files$"), "files.read", "file"),
    ("GET",    re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})$"), "files.read", "file"),
    ("DELETE", re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})$"), "files.manage", "file"),
    ("POST",   re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})/restore$"), "files.manage", "file"),
    ("GET",    re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})/versions$"), "files.read", "file"),
    ("GET",    re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})/versions/(?P<versionId>{UUID_RE})$"), "files.read", "version"),
    ("GET",    re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})/versions/(?P<versionId>{UUID_RE})/download$"), "files.read", "version"),
    ("POST",   re.compile(rf"^/api/v1/files/(?P<id>{UUID_RE})/versions/(?P<versionId>{UUID_RE})/restore$"), "files.manage", "file"),
    ("GET",    re.compile(r"^/api/v1/intake$"), "intake.read", "intake"),
    ("GET",    re.compile(rf"^/api/v1/intake/(?P<id>{UUID_RE})$"), "intake.read", "intake"),
    ("PUT",    re.compile(rf"^/api/v1/intake/(?P<id>{UUID_RE})/assignment$"), "intake.manage", "intake"),
]

PUBLIC_PREFIXES = ("/health", "/ready", "/docs", "/redoc", "/openapi")


def _rid(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    return rid if rid else str(uuid4())


def _error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "requestId": _rid(request)},
    )


def _match(method: str, path: str):
    for m, pattern, permission, object_type in ROUTES:
        if m != method:
            continue
        match = pattern.match(path)
        if match:
            return permission, object_type, match.groupdict()
    return None


async def _call_d(
    request: Request,
    action: str,
    object_type: str,
    object_id: str | None,
    order_id: str | None,
) -> tuple[int, dict | None]:
    """Вызов D /internal/v1/auth/check. Возвращает (status, json)."""
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return 401, None
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(
                f"{settings.da_auth_url}/internal/v1/auth/check",
                json={
                    "action": action,
                    "objectType": object_type,
                    "objectId": object_id,
                    "orderId": order_id,
                },
                headers={
                    "X-Service-Token": settings.da_internal_token,
                    "Authorization": auth_header,
                },
            )
    except httpx.HTTPError:
        return 503, None
    try:
        data = resp.json()
    except ValueError:
        return 503, None
    return resp.status_code, data


async def d_auth_middleware(request: Request, call_next):
    path = request.url.path
    if any(path == p or path.startswith(p + "/") for p in PUBLIC_PREFIXES):
        return await call_next(request)

    method = request.method.upper()
    matched = _match(method, path)
    if matched is None:
        return await call_next(request)

    permission, object_type, groups = matched

    # dev-mode: без Authorization пропускаем
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        if settings.da_auth_dev_mode:
            return await call_next(request)
        return _error(request, 401, "UNAUTHENTICATED", "Authorization header required")

    if not auth_header.startswith("Bearer "):
        return _error(request, 401, "UNAUTHENTICATED", "Bearer token required")

    if object_type == "version":
        object_id = groups.get("versionId")
    else:
        object_id = groups.get("id")

    order_id = request.query_params.get("orderId")

    status, data = await _call_d(request, permission, object_type, object_id, order_id)
    if status == 401:
        return _error(request, 401, "UNAUTHENTICATED", "invalid or expired session")
    if status == 503 or data is None:
        return _error(request, 503, "SERVICE_UNAVAILABLE", "auth service unavailable")
    if status != 200:
        return _error(request, 503, "SERVICE_UNAVAILABLE", "auth service error")
    if not data.get("allowed"):
        return _error(request, 403, "FORBIDDEN", "access denied")

    request.state.user_id = data.get("userId")
    return await call_next(request)


async def ensure_order_access(request: Request, order_id: UUID | None) -> JSONResponse | None:
    """Проверка membership для конкретного заказа.

    Возвращает None, если доступ разрешён, иначе JSONResponse с ошибкой.
    Кэширует результат в request.state._order_access_cache.
    """
    if order_id is None:
        return None  # непривязанные файлы — доступ уже проверен middleware

    cache: dict[str, bool] = getattr(request.state, "_order_access_cache", None)
    if cache is None:
        cache = {}
        request.state._order_access_cache = cache
    key = str(order_id)
    if key in cache:
        return None if cache[key] else _error(request, 403, "FORBIDDEN", "access denied")

    status, data = await _call_d(
        request, "files.read", "file", None, str(order_id)
    )
    if status == 401:
        return _error(request, 401, "UNAUTHENTICATED", "invalid session")
    if status == 503 or data is None:
        return _error(request, 503, "SERVICE_UNAVAILABLE", "auth service unavailable")
    if status != 200:
        return _error(request, 503, "SERVICE_UNAVAILABLE", "auth service error")
    allowed = bool(data.get("allowed"))
    cache[key] = allowed
    if not allowed:
        return _error(request, 403, "FORBIDDEN", "access denied")
    return None

def ensure_a_reachable() -> bool:
    """Проверка доступности A (core-web). Нужна для B-14: при недоступности A
    физическая/логическая очистка связанного с заказом файла откладывается.
    """
    try:
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(f"{settings.da_core_url}/health")
        return resp.status_code == 200
    except httpx.HTTPError:
        return False