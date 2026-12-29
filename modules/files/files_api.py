"""Эндпоинты /api/v1/files и /api/v1/files/{id}/versions/*.

Коммит #6: listFiles, getFile, deleteFile, restoreFile,
listVersions, getVersion, downloadVersion, restoreVersion.
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from files import storage
from files.audit import record_audit
from files.auth import current_user_id
from files.d_auth import ensure_order_access 
from files.db import get_session
from files.models import File as FileModel, FileVersion
from files.schemas import Error, File, FilePage, Version, VersionPage

router = APIRouter(prefix="/api/v1", tags=["B"])


def _etag(revision: int) -> str:
    return f'"{revision}"'


def _vid_etag(sha256: str) -> str:
    return f'"{sha256}"'


def _rid(request: Request) -> UUID:
    rid = getattr(request.state, "request_id", None)
    try:
        return UUID(rid)
    except (TypeError, ValueError):
        return uuid4()


def _error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    body = Error(code=code, message=message, requestId=_rid(request)).model_dump(mode="json")
    return JSONResponse(status_code=status, content=body)


def _to_version(v: FileVersion) -> Version:
    return Version(
        id=v.id, fileId=v.file_id, number=v.number, name=v.name,
        mediaType=v.media_type, size=v.size, sha256=v.sha256,
        authorId=v.author_id, createdAt=v.created_at,
        source=v.source, visibility=v.visibility,
    )


def _to_file(f: FileModel, v: FileVersion) -> File:
    return File(
        id=f.id, orderId=f.order_id,
        deleted=(f.state == "deleted"),
        currentVersion=_to_version(v),
    )


def _check_if_match(request: Request, file_row: FileModel) -> JSONResponse | None:
    im = request.headers.get("If-Match")
    if im is None:
        return _error(request, 428, "PRECONDITION_REQUIRED", "If-Match required")
    im_norm = im.strip()
    if im_norm.startswith("W/"):
        im_norm = im_norm[2:]
    if im_norm == "*":
        return None
    if im_norm != _etag(file_row.revision):
        return _error(request, 412, "PRECONDITION_FAILED", "If-Match mismatch")
    return None


# ---- GET /files ----

@router.get("/files")
def list_files(
    request: Request,
    orderId: UUID | None = None,
    deleted: bool = False,
    page: int = 1,
    pageSize: int = 20,
    db: Session = Depends(get_session),
):
    if page < 1 or pageSize < 1 or pageSize > 100:
        return _error(request, 400, "VALIDATION_ERROR", "invalid pagination")
    base = select(FileModel).where(FileModel.current_version_id.is_not(None))
    if orderId is not None:
        base = base.where(FileModel.order_id == orderId)
    base = base.where(FileModel.state == ("deleted" if deleted else "active"))
    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = db.execute(
        base.order_by(FileModel.created_at.asc(), FileModel.id.asc())
        .offset((page - 1) * pageSize).limit(pageSize)
    ).scalars().all()
    vids = [f.current_version_id for f in rows if f.current_version_id]
    versions: dict[UUID, FileVersion] = {}
    if vids:
        for v in db.execute(select(FileVersion).where(FileVersion.id.in_(vids))).scalars():
            versions[v.id] = v
    data = []
    for f in rows:
        v = versions.get(f.current_version_id) if f.current_version_id else None
        if v:
            data.append(_to_file(f, v))
    return JSONResponse(
        status_code=200,
        content=FilePage(data=data, totalItems=total, page=page, pageSize=pageSize).model_dump(mode="json"),
    )


# ---- GET /files/{id} ----

@router.get("/files/{id}")
def get_file(id: UUID, request: Request, db: Session = Depends(get_session)):
    f = db.get(FileModel, id)
    if f is None or f.state == "deleted" or f.current_version_id is None:
        return _error(request, 404, "NOT_FOUND", "file not found")
    err = ensure_order_access(request, f.order_id)    
    if err is not None:
        return err
    v = db.get(FileVersion, f.current_version_id)
    if v is None:
        return _error(request, 404, "NOT_FOUND", "file not found")
    return JSONResponse(
        status_code=200,
        content=_to_file(f, v).model_dump(mode="json"),
        headers={"ETag": _etag(f.revision)},
    )


# ---- DELETE /files/{id} ----

@router.delete("/files/{id}", status_code=204)
def delete_file(id: UUID, request: Request, db: Session = Depends(get_session)):
    f = db.execute(select(FileModel).where(FileModel.id == id).with_for_update()).scalar_one_or_none()
    if f is None:
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "file not found")
    if f.state == "deleted":
        db.rollback()
        return JSONResponse(status_code=204, content=None)

    # membership — проверка доступа к заказу
    err = ensure_order_access(request, f.order_id)
    if err is not None:
        db.rollback()
        return err

    im_err = _check_if_match(request, f)
    if im_err is not None:
        db.rollback()
        return im_err

    # B-14: при недоступности A отложить очистку связанного с заказом файла
    if f.order_id is not None:
        from files.d_auth import ensure_a_reachable
        if not ensure_a_reachable():
            db.rollback()
            return _error(
                request, 503, "SERVICE_UNAVAILABLE",
                "module A unavailable, deletion postponed",
            )

    f.state = "deleted"
    f.deleted_at = datetime.now(timezone.utc)
    f.deleted_by = current_user_id(request)
    f.revision += 1
    from files.audit import record_audit
    record_audit(
        db, event_type="file.delete", object_type="file",
        object_id=f.id, action="delete",
        actor_id=current_user_id(request),
        correlation_id=getattr(request.state, "request_id", None),
        extra={"order_id": str(f.order_id) if f.order_id else None},
    )
    db.commit()
    return JSONResponse(status_code=204, content=None)


# ---- POST /files/{id}/restore ----

@router.post("/files/{id}/restore")
def restore_file(id: UUID, request: Request, db: Session = Depends(get_session)):
    if request.headers.get("Idempotency-Key") is None:
        return _error(request, 400, "VALIDATION_ERROR", "Idempotency-Key required")
    f = db.execute(select(FileModel).where(FileModel.id == id).with_for_update()).scalar_one_or_none()
    if f is None:
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "file not found")
    if f.state == "active":
        db.rollback()
        v = db.get(FileVersion, f.current_version_id) if f.current_version_id else None
        if v is None:
            return _error(request, 404, "NOT_FOUND", "current version missing")
        return JSONResponse(
            status_code=200,
            content=_to_file(f, v).model_dump(mode="json"),
            headers={"ETag": _etag(f.revision)},
        )
    err = ensure_order_access(request, f.order_id)
    if err is not None:
        db.rollback()
        return err
    im_err = _check_if_match(request, f)
    if im_err is not None:
        db.rollback()
        return im_err
    f.state = "active"
    f.deleted_at = None
    f.deleted_by = None
    f.delete_reason = None
    f.revision += 1
    
    record_audit(
    db, event_type="file.restore", object_type="file",
    object_id=f.id, action="restore",
    actor_id=current_user_id(request),
    correlation_id=getattr(request.state, "request_id", None),
    extra={"order_id": str(f.order_id) if f.order_id else None},
    
    )
    db.commit()
    v = db.get(FileVersion, f.current_version_id) if f.current_version_id else None
    if v is None:
        return _error(request, 404, "NOT_FOUND", "current version missing")
    return JSONResponse(
        status_code=200,
        content=_to_file(f, v).model_dump(mode="json"),
        headers={"ETag": _etag(f.revision)},
    )


# ---- GET /files/{id}/versions ----

@router.get("/files/{id}/versions")
def list_versions(
    id: UUID, request: Request,
    page: int = 1, pageSize: int = 20,
    db: Session = Depends(get_session),
):
    if page < 1 or pageSize < 1 or pageSize > 100:
        return _error(request, 400, "VALIDATION_ERROR", "invalid pagination")
    f = db.get(FileModel, id)
    if f is None:
        return _error(request, 404, "NOT_FOUND", "file not found")
    err = ensure_order_access(request, f.order_id)
    if err is not None:
        return err
    total = db.execute(
        select(func.count()).select_from(FileVersion).where(FileVersion.file_id == id)
    ).scalar_one()
    rows = db.execute(
        select(FileVersion).where(FileVersion.file_id == id)
        .order_by(FileVersion.number.asc())
        .offset((page - 1) * pageSize).limit(pageSize)
    ).scalars().all()
    return JSONResponse(
        status_code=200,
        content=VersionPage(
            data=[_to_version(v) for v in rows],
            totalItems=total, page=page, pageSize=pageSize,
        ).model_dump(mode="json"),
    )


# ---- GET /files/{id}/versions/{versionId} ----

@router.get("/files/{id}/versions/{versionId}")
def get_version(
    id: UUID, versionId: UUID, request: Request,
    db: Session = Depends(get_session),
):
    f = db.get(FileModel, id)
    if f is None:
        return _error(request, 404, "NOT_FOUND", "file not found")
    v = db.get(FileVersion, versionId)
    if v is None or v.file_id != id:
        return _error(request, 404, "NOT_FOUND", "version not found")
    err = ensure_order_access(request, f.order_id)
    if err is not None:
        return err
    return JSONResponse(
        status_code=200,
        content=_to_version(v).model_dump(mode="json"),
        headers={"ETag": _vid_etag(v.sha256)},
    )


# ---- GET /files/{id}/versions/{versionId}/download ----

def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    if not header.startswith("bytes="):
        return None
    rng = header[6:].strip()
    if "," in rng or "-" not in rng:
        return None
    start_s, end_s = rng.split("-", 1)
    if start_s == "":
        try:
            n = int(end_s)
        except ValueError:
            return None
        if n <= 0 or n > size:
            return None
        return (size - n, size - 1)
    try:
        start = int(start_s)
    except ValueError:
        return None
    if start < 0 or start >= size:
        return None
    if end_s == "":
        return (start, size - 1)
    try:
        end = int(end_s)
    except ValueError:
        return None
    if end < start or end >= size:
        return None
    return (start, end)


@router.get("/files/{id}/versions/{versionId}/download")
def download_version(
    id: UUID, versionId: UUID, request: Request,
    db: Session = Depends(get_session),
):
    f = db.get(FileModel, id)
    if f is None or f.state == "deleted":
        return _error(request, 404, "NOT_FOUND", "file not found")
    v = db.get(FileVersion, versionId)
    if v is None or v.file_id != id:
        return _error(request, 404, "NOT_FOUND", "version not found")
    err = ensure_order_access(request, f.order_id)
    if err is not None:
        return err
    size = v.size
    etag = _vid_etag(v.sha256)
    base_headers = {
        "ETag": etag,
        "Accept-Ranges": "bytes",
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(v.name)}",
    }

    rng = request.headers.get("Range")
    if_range = request.headers.get("If-Range")
    if rng and if_range and if_range.strip() != etag:
        rng = None

    if rng:
        parsed = _parse_range(rng, size)
        if parsed is None:
            return JSONResponse(
                status_code=416,
                content=Error(
                    code="RANGE_NOT_SATISFIABLE",
                    message="invalid range",
                    requestId=_rid(request),
                ).model_dump(mode="json"),
                headers={"Content-Range": f"bytes */{size}", **base_headers},
            )
        start, end = parsed
        length = end - start + 1
        return StreamingResponse(
            storage.iter_range(v.object_key, start, length),
            status_code=206,
            headers={
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{size}",
                "Content-Length": str(length),
            },
            media_type="application/octet-stream",
        )

    return StreamingResponse(
        storage.iter_file(v.object_key),
        status_code=200,
        headers={**base_headers, "Content-Length": str(size)},
        media_type="application/octet-stream",
    )


# ---- POST /files/{id}/versions/{versionId}/restore ----

@router.post("/files/{id}/versions/{versionId}/restore", status_code=201)
def restore_version(
    id: UUID, versionId: UUID, request: Request,
    db: Session = Depends(get_session),
):
    if request.headers.get("Idempotency-Key") is None:
        return _error(request, 400, "VALIDATION_ERROR", "Idempotency-Key required")

    f = db.execute(select(FileModel).where(FileModel.id == id).with_for_update()).scalar_one_or_none()
    if f is None or f.state == "deleted":
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "file not found")

    err = ensure_order_access(request, f.order_id)
    if err is not None:
        db.rollback()
        return err
    
    im_err = _check_if_match(request, f)
    if im_err is not None:
        db.rollback()
        return im_err

    v = db.get(FileVersion, versionId)
    if v is None or v.file_id != id:
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "version not found")

    new_vid = uuid4()
    new_key = storage.permanent_key(str(new_vid))
    try:
        if not storage.exists(v.object_key):
            db.rollback()
            return _error(request, 500, "INTERNAL_ERROR", "source object missing")
        dst_path = storage._resolve_safe(new_key)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        with dst_path.open("wb") as dst:
            for chunk in storage.iter_file(v.object_key):
                dst.write(chunk)
    except Exception as exc:
        db.rollback()
        try:
            storage.delete(new_key)
        except Exception:
            pass
        return _error(request, 500, "INTERNAL_ERROR", f"copy failed: {exc}")

    max_number = db.execute(
        select(func.coalesce(func.max(FileVersion.number), 0)).where(FileVersion.file_id == id)
    ).scalar_one()
    new_v = FileVersion(
        id=new_vid, file_id=id, number=max_number + 1,
        name=v.name, media_type=v.media_type, size=v.size, sha256=v.sha256,
        object_key=new_key, author_id=current_user_id(request),
        source=v.source, visibility=v.visibility,
        restored_from_version_id=v.id,
    )
    db.add(new_v)
    f.current_version_id = new_vid
    f.revision += 1
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        try:
            storage.delete(new_key)
        except Exception:
            pass
        return _error(request, 500, "INTERNAL_ERROR", f"db error: {exc}")

    return JSONResponse(
        status_code=201,
        content=_to_version(new_v).model_dump(mode="json"),
        headers={
            "ETag": _etag(f.revision),
            "Location": f"/api/v1/files/{id}/versions/{new_vid}",
        },
    )