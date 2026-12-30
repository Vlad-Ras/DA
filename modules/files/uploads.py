"""Реальные эндпоинты /api/v1/uploads.

Коммит #4: POST /uploads, GET /uploads/{id}, DELETE /uploads/{id}.
Коммит #5: PATCH /uploads/{id} (append с Upload-Offset), POST /uploads/{id}/complete.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from files import storage
from files.audit import record_audit
from files.auth import current_user_id, current_user_kind
from files.config import settings
from files.db import get_session
from files.models import File, FileVersion, UploadSession
from files.schemas import Error, Upload, UploadInput, UploadOffsetConflict
from files.d_auth import ensure_order_access

router = APIRouter(prefix="/api/v1", tags=["B"])

MAX_CHUNK_SIZE = 8_388_608  # 8 МиБ
UPLOAD_TTL_HOURS = 24


def _rid(request: Request) -> UUID:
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


def _offset_conflict(request: Request, current_offset: int, message: str = "offset mismatch") -> JSONResponse:
    body = UploadOffsetConflict(
        code="UPLOAD_OFFSET_MISMATCH",
        message=message,
        requestId=_rid(request),
        offset=current_offset,
    ).model_dump(mode="json")
    return JSONResponse(
        status_code=409,
        content=body,
        headers={"Upload-Offset": str(current_offset)},
    )


# ---- POST /uploads ----

@router.post("/uploads", status_code=201)
def create_upload(
    body: UploadInput,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)
    user_kind = current_user_kind(request)

    err = ensure_order_access(request, body.orderId)
    if err is not None:
        return err
    
    if body.source == "email":
        return _error(request, 422, "VALIDATION_ERROR",
                      "source=email is reserved for email import")

    if user_kind in ("client", "partner") and body.orderId is None:
        return _error(request, 422, "VALIDATION_ERROR",
                      "external user cannot create unattached materials")

    target_file_id: UUID | None = None
    if body.fileId is not None:
        file_row = db.get(File, body.fileId)
        if file_row is None or file_row.state == "deleted":
            return _error(request, 404, "NOT_FOUND", "file not found")
        target_file_id = file_row.id

    total_pending = db.execute(
        select(func.coalesce(func.sum(UploadSession.size), 0)).where(
            UploadSession.state == "pending"
        )
    ).scalar_one()
    if total_pending + body.size > settings.da_file_quota_bytes:
        return _error(request, 507, "QUOTA_EXCEEDED", "not enough space in quota")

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
    record_audit(
        db, event_type="upload.create", object_type="upload",
        object_id=session_id, action="create",
        actor_id=user_id, correlation_id=getattr(request.state, "request_id", None),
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


# ---- GET /uploads/{id} ----

@router.get("/uploads/{id}")
def get_upload(
    id: UUID,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)
    session_row = db.get(UploadSession, id)
    if session_row is None or session_row.owner_id != user_id:
        return _error(request, 404, "NOT_FOUND", "upload not found")

    return JSONResponse(
        status_code=200,
        content=_to_upload(session_row).model_dump(mode="json"),
        headers={"Upload-Offset": str(session_row.offset)},
    )


# ---- PATCH /uploads/{id} ----

@router.patch("/uploads/{id}")
async def append_upload(
    id: UUID,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)

    offset_header = request.headers.get("Upload-Offset")
    if offset_header is None:
        return _error(request, 400, "VALIDATION_ERROR", "Upload-Offset header required")
    try:
        expected_offset = int(offset_header)
    except ValueError:
        return _error(request, 400, "VALIDATION_ERROR", "Upload-Offset must be integer")

    session_row = db.get(UploadSession, id)
    if session_row is None or session_row.owner_id != user_id:
        return _error(request, 404, "NOT_FOUND", "upload not found")

    if session_row.state != "pending":
        return _error(request, 409, "CONFLICT", f"upload state is {session_row.state}")

    if session_row.expires_at < datetime.now(timezone.utc):
        return _error(request, 409, "CONFLICT", "upload expired")

    if expected_offset != session_row.offset:
        return _offset_conflict(request, session_row.offset)

    err = ensure_order_access(request, session_row.order_id)
    if err is not None:
        return err
    
    # capture values before streaming
    current_offset = session_row.offset
    max_chunk_size = session_row.max_chunk_size
    session_size = session_row.size
    temp_key = session_row.temp_key

    # read body (async, no lock held)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_chunk_size:
            return _error(request, 413, "PAYLOAD_TOO_LARGE",
                          f"chunk exceeds {max_chunk_size} bytes")
        chunks.append(chunk)

    if total == 0:
        return _error(request, 400, "VALIDATION_ERROR", "empty chunk")

    new_offset = current_offset + total
    if new_offset > session_size:
        return _error(request, 413, "PAYLOAD_TOO_LARGE",
                      "would exceed declared size")

    # write to file
    try:
        path = storage._resolve_safe(temp_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            with path.open("r+b") as f:
                f.seek(current_offset)
                for c in chunks:
                    f.write(c)
                f.truncate(new_offset)
        else:
            if current_offset != 0:
                return _error(request, 500, "INTERNAL_ERROR",
                              "file missing for non-zero offset")
            with path.open("wb") as f:
                for c in chunks:
                    f.write(c)
    except Exception as exc:
        return _error(request, 500, "INTERNAL_ERROR", f"file write failed: {exc}")

    # optimistic update: WHERE offset = expected
    result = db.execute(
        update(UploadSession)
        .where(UploadSession.id == id, UploadSession.offset == current_offset)
        .values(offset=new_offset)
    )
    if result.rowcount == 0:
        db.rollback()
        db.expire_all()
        fresh = db.get(UploadSession, id)
        fresh_offset = fresh.offset if fresh else 0
        return _offset_conflict(request, fresh_offset, message="concurrent update")

    db.commit()
    db.refresh(session_row)

    return JSONResponse(
        status_code=200,
        content=_to_upload(session_row).model_dump(mode="json"),
        headers={"Upload-Offset": str(session_row.offset)},
    )


# ---- DELETE /uploads/{id} ----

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

    if session_row.state == "complete":
        return _error(request, 409, "CONFLICT", "upload already complete")

    if session_row.state == "cancelled":
        return JSONResponse(status_code=204, content=None)

    if session_row.temp_key:
        try:
            storage.delete(session_row.temp_key)
        except storage.StorageError:
            pass

    session_row.state = "cancelled"
    session_row.cancelled_at = datetime.now(timezone.utc)
    db.commit()

    return JSONResponse(status_code=204, content=None)


# ---- POST /uploads/{id}/complete ----

@router.post("/uploads/{id}/complete")
def complete_upload(
    id: UUID,
    request: Request,
    db: Session = Depends(get_session),
):
    user_id = current_user_id(request)

    # Lock session for the whole operation (sync endpoint — runs in threadpool,
    # so blocking here does not block the event loop).
    session_row = db.execute(
        select(UploadSession).where(UploadSession.id == id).with_for_update()
    ).scalar_one_or_none()

    if session_row is None or session_row.owner_id != user_id:
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "upload not found")

    # Idempotency: already complete → same result
    if session_row.state == "complete":
        db.rollback()
        return JSONResponse(
            status_code=200,
            content=_to_upload(session_row).model_dump(mode="json"),
            headers={"Upload-Offset": str(session_row.offset)},
        )

    if session_row.state != "pending":
        db.rollback()
        return _error(request, 409, "CONFLICT", f"upload state is {session_row.state}")

    if session_row.offset != session_row.size:
        db.rollback()
        return _error(
            request, 422, "VALIDATION_ERROR",
            f"size mismatch: got {session_row.offset}, expected {session_row.size}",
        )

    err = ensure_order_access(request, session_row.order_id)
    if err is not None:
        return err

    temp_key = session_row.temp_key
    if not storage.exists(temp_key):
        db.rollback()
        return _error(request, 422, "VALIDATION_ERROR", "no data uploaded")

    # Copy to permanent with on-the-fly SHA-256
    version_id = uuid4()
    permanent_key = storage.permanent_key(str(version_id))
    permanent_path = storage._resolve_safe(permanent_key)
    permanent_path.parent.mkdir(parents=True, exist_ok=True)

    h = hashlib.sha256()
    total = 0
    try:
        with permanent_path.open("wb") as dst:
            for chunk in storage.iter_file(temp_key):
                h.update(chunk)
                total += len(chunk)
                dst.write(chunk)
    except Exception as exc:
        db.rollback()
        permanent_path.unlink(missing_ok=True)
        return _error(request, 500, "INTERNAL_ERROR", f"copy failed: {exc}")

    actual_sha = h.hexdigest()

    if total != session_row.size:
        db.rollback()
        permanent_path.unlink(missing_ok=True)
        return _error(request, 422, "VALIDATION_ERROR",
                      f"size mismatch: got {total}, expected {session_row.size}")

    if actual_sha != session_row.sha256_expected:
        db.rollback()
        permanent_path.unlink(missing_ok=True)
        return _error(request, 422, "VALIDATION_ERROR", "sha256 mismatch")

    # DB changes (lock still held)
    try:
        if session_row.target_file_id:
            file_row = db.execute(
                select(File).where(File.id == session_row.target_file_id).with_for_update()
            ).scalar_one_or_none()
            if file_row is None or file_row.state == "deleted":
                db.rollback()
                permanent_path.unlink(missing_ok=True)
                return _error(request, 404, "NOT_FOUND", "target file not found")
        else:
            file_row = File(
                id=uuid4(),
                order_id=session_row.order_id,
                author_id=user_id,
                state="active",
                revision=1,
            )
            db.add(file_row)
            db.flush()

        max_number = db.execute(
            select(func.coalesce(func.max(FileVersion.number), 0)).where(
                FileVersion.file_id == file_row.id
            )
        ).scalar_one()
        next_number = max_number + 1

        version = FileVersion(
            id=version_id,
            file_id=file_row.id,
            number=next_number,
            name=session_row.name,
            media_type=session_row.media_type,
            size=session_row.size,
            sha256=actual_sha,
            object_key=permanent_key,
            author_id=user_id,
            source=session_row.source,
            visibility=session_row.visibility,
        )
        db.add(version)

        file_row.current_version_id = version_id
        if next_number > 1:
            file_row.revision += 1

        session_row.state = "complete"
        session_row.completed_at = datetime.now(timezone.utc)
        session_row.sha256_actual = actual_sha
        session_row.result_file_id = file_row.id
        session_row.result_version_id = version_id

        record_audit(
        db, event_type="file.version.create", object_type="version",
        object_id=version_id, action="create",
        actor_id=user_id,
        correlation_id=getattr(request.state, "request_id", None),
        extra={"file_id": str(file_row.id), "order_id": str(session_row.order_id) if session_row.order_id else None},
        )

        db.commit()
    except Exception as exc:
        db.rollback()
        permanent_path.unlink(missing_ok=True)
        return _error(request, 500, "INTERNAL_ERROR", f"db error: {exc}")

    # Cleanup temp upload file
    try:
        storage.delete(temp_key)
    except Exception:
        pass

    return JSONResponse(
        status_code=200,
        content=_to_upload(session_row).model_dump(mode="json"),
        headers={"Upload-Offset": str(session_row.offset)},
    )