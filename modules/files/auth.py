"""Авторизация: userId из request.state (заполняет d_auth middleware)."""
from __future__ import annotations

from uuid import UUID

from fastapi import Request

from files.config import settings

_DEV_USER = UUID("00000000-0000-0000-0000-000000000001")


def current_user_id(request: Request) -> UUID:
    """userId из D (после middleware) или dev-fallback."""
    state_user = getattr(request.state, "user_id", None)
    if state_user:
        return UUID(str(state_user))

    if settings.da_auth_dev_mode:
        raw = request.headers.get("X-User-Id")
        if raw:
            try:
                return UUID(raw)
            except ValueError:
                pass
        return _DEV_USER

    return _DEV_USER


def current_user_kind(request: Request) -> str:
    """Тип пользователя: employee | client | partner | administrator.

    TODO: получать из D /api/v1/auth/me. Пока всегда employee —
    D уже проверил permission через /auth/check.
    """
    return "employee"