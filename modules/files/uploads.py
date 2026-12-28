"""Реальные эндпоинты /api/v1/uploads.

Коммит #4: POST /uploads, GET /uploads/{id}, DELETE /uploads/{id}.
PATCH /uploads/{id} (append) и POST /uploads/{id}/complete — в следующих коммитах.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from files import storage
from files.auth import current_user_id, current_user_kind
from files.config import settings
from files.db import get_session
from files.models import File, FileVersion, UploadSession
from files.schemas import Error, Upload, UploadInput

router = APIRouter(prefix="/api/v1", tags=["B"])

# Константы по контракту / ТЗ
MAX_CHUNK_SIZE = 8_388_608  # 8 МиБ
UPLOAD_TTL_HOURS = 24


def _rid(request: Request) -> UUID:
    """requestId для ответа: из middleware (валидный UUID)."""
    rid = getattr(request.state, "request_id", None)
    try:
        return UUID(rid)
    except (TypeError, ValueError):
        return uuid4()


def _error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    body = Error(code=code, message=message, requestId=_rid(request)).model_dump(mode="json")
    return JSONResponse(status_code=status, content=body)


def _to_upload(session: UploadSession) -> Upload:
    return Upload(
        id=session.id,
        offset=session.offset,
        size=session.size,
        state=session.state,  # type: ignore[arg-type]
        fileId=session.result_file_id,
        versionId=session.result_version_id,
        maxChunkSize=session.max_chunk_size,
        expiresAt=session.expires_at,
    )


@router.post("/uploads", status_code=201)
def create_upload(
    body: UploadInput,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)
    user_kind = current_user_kind(request)

    # 1. source=email — зарезервирован для импорта, не для пользовательских запросов
    if body.source == "email":
        return _error(
            request, 422, "VALIDATION_ERROR",
            "source=email is reserved for email import",
        )

    # 2. Внешний пользователь не создаёт непривязанные материалы
    if user_kind in ("client", "partner") and body.orderId is None:
        return _error(
            request, 422, "VALIDATION_ERROR",
            "external user cannot create unattached materials",
        )

    # 3. fileId, если указан — файл должен существовать (иначе 404 по контракту)
    target_file_id: UUID | None = None
    if body.fileId is not None:
        file_row = db.get(File, body.fileId)
        if file_row is None or file_row.state == "deleted":
            return _error(request, 404, "NOT_FOUND", "file not found")
        target_file_id = file_row.id

    # 4. Квота: сумма size активных (pending) сессий + size новой <= quota
    total_pending = db.execute(
        select(func.coalesce(func.sum(UploadSession.size), 0)).where(
            UploadSession.state == "pending"
        )
    ).scalar_one()
    if total_pending + body.size > settings.da_file_quota_bytes:
        return _error(
            request, 507, "QUOTA_EXCEEDED",
            "not enough space in quota",
        )

    # 5. Создаём сессию
    session_id = uuid4()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=UPLOAD_TTL_HOURS)
    temp_key = storage.upload_key(str(session_id))

    session_row = UploadSession(
        id=session_id,
        owner_id=user_id,
        state="pending",
        size=body.size,
        offset=0,
        sha256_expected=body.sha256,
        max_chunk_size=MAX_CHUNK_SIZE,
        name=body.name,
        media_type=body.mediaType,
        visibility=body.visibility,
        source=body.source,
        order_id=body.orderId,
        target_file_id=target_file_id,
        temp_key=temp_key,
        expires_at=expires_at,
    )
    db.add(session_row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _error(request, 409, "CONFLICT", "could not create upload session")

    return JSONResponse(
        status_code=201,
        content=_to_upload(session_row).model_dump(mode="json"),
        headers={
            "Location": f"/api/v1/uploads/{session_id}",
            "Upload-Offset": "0",
        },
    )


@router.get("/uploads/{id}")
def get_upload(
    id: UUID,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)
    session_row = db.get(UploadSession, id)
    if session_row is None or session_row.owner_id != user_id:
        # Чужой объект = отсутствующий
        return _error(request, 404, "NOT_FOUND", "upload not found")

    return JSONResponse(
        status_code=200,
        content=_to_upload(session_row).model_dump(mode="json"),
        headers={"Upload-Offset": str(session_row.offset)},
    )


@router.delete("/uploads/{id}", status_code=204)
def cancel_upload(
    id: UUID,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)
    session_row = db.get(UploadSession, id)
    if session_row is None or session_row.owner_id != user_id:
        return _error(request, 404, "NOT_FOUND", "upload not found")

    # Complete не отменяем
    if session_row.state == "complete":
        return _error(request, 409, "CONFLICT", "upload already complete")

    # Идемпотентность: если уже cancelled — 204
    if session_row.state == "cancelled":
        return JSONResponse(status_code=204, content=None)

    # Удаляем временный объект (если успел появиться)
    if session_row.temp_key:
        try:
            storage.delete(session_row.temp_key)
        except storage.StorageError:
            pass

    session_row.state = "cancelled"
    session_row.cancelled_at = datetime.now(timezone.utc)
    db.commit()

    return JSONResponse(status_code=204, content=None)