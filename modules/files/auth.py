"""Авторизация: пока dev-заглушка. TODO: интеграция с D /internal/v1/auth/check."""
from __future__ import annotations

from uuid import UUID

from fastapi import Request

# TODO: заменить на реальную проверку через D (X-Service-Token + Bearer).
_DEV_USER = UUID("00000000-0000-0000-0000-000000000001")


def current_user_id(request: Request) -> UUID:
    """Возвращает id текущего пользователя.

    В dev-режиме: берём из X-User-Id, иначе фиксированный dev-пользователь.
    После интеграции с D: Authorization Bearer + X-Service-Token → /internal/v1/auth/check.
    """
    raw = request.headers.get("X-User-Id")
    if raw:
        try:
            return UUID(raw)
        except ValueError:
            pass
    return _DEV_USER


def current_user_kind(request: Request) -> str:
    """Тип пользователя: employee | client | partner | administrator.
    Пока всегда employee. TODO: из ответа D."""
    return "employee"