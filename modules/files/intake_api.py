"""Эндпоинты /api/v1/intake."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from files.auth import current_user_kind
from files.db import get_session
from files.models import File as FileModel, FileVersion
from files.schemas import Error
from files.d_auth import ensure_order_access

router = APIRouter(prefix="/api/v1", tags=["B"])


class Intake(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    fileId: UUID
    source: str
    receivedAt: datetime
    orderId: UUID | None = None


class IntakePage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: list[Intake]
    totalItems: int
    page: int
    pageSize: int


class AssignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orderId: UUID


def _rid(request: Request) -> UUID:
    rid = getattr(request.state, "request_id", None)
    try:
        return UUID(rid)
    except (TypeError, ValueError):
        return uuid4()


def _error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    body = Error(code=code, message=message, requestId=_rid(request)).model_dump(mode="json")
    return JSONResponse(status_code=status, content=body)


def _to_intake(f: FileModel, v: FileVersion) -> Intake:
    return Intake(
        id=f.id, fileId=f.id, source=v.source,
        receivedAt=v.created_at, orderId=f.order_id,
    )


@router.get("/intake")
def list_intake(
    request: Request,
    orderId: UUID | None = None,
    page: int = 1,
    pageSize: int = 20,
    db: Session = Depends(get_session),
):
    if page < 1 or pageSize < 1 or pageSize > 100:
        return _error(request, 400, "VALIDATION_ERROR", "invalid pagination")
    base = select(FileModel).where(
        FileModel.current_version_id.is_not(None),
        FileModel.state == "active",
    )
    if orderId is not None:
        base = base.where(FileModel.order_id == orderId)
    else:
        base = base.where(FileModel.order_id.is_(None))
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
            data.append(_to_intake(f, v))
    return JSONResponse(
        status_code=200,
        content=IntakePage(data=data, totalItems=total, page=page, pageSize=pageSize).model_dump(mode="json"),
    )


@router.get("/intake/{id}")
def get_intake(id: UUID, request: Request, db: Session = Depends(get_session)):
    f = db.get(FileModel, id)
    if f is None or f.state != "active" or f.current_version_id is None:
        return _error(request, 404, "NOT_FOUND", "intake not found")
    v = db.get(FileVersion, f.current_version_id)
    if v is None:
        return _error(request, 404, "NOT_FOUND", "intake not found")
    return JSONResponse(status_code=200, content=_to_intake(f, v).model_dump(mode="json"))


@router.put("/intake/{id}/assignment")
def assign_intake(
    id: UUID, body: AssignBody, request: Request,
    db: Session = Depends(get_session),
):
    if current_user_kind(request) not in ("employee", "administrator"):
        return _error(request, 403, "FORBIDDEN", "internal user only")

    err = ensure_order_access(request, body.orderId)
    if err is not None:
        return err
    
    f = db.execute(
        select(FileModel).where(FileModel.id == id).with_for_update()
    ).scalar_one_or_none()
    if f is None or f.state != "active" or f.current_version_id is None:
        db.rollback()
        return _error(request, 404, "NOT_FOUND", "intake not found")
    f.order_id = body.orderId
    f.revision += 1
    db.commit()
    v = db.get(FileVersion, f.current_version_id)
    if v is None:
        return _error(request, 404, "NOT_FOUND", "version missing")
    return JSONResponse(
        status_code=200,
        content=_to_intake(f, v).model_dump(mode="json"),
        headers={"ETag": f'"{f.revision}"'},
    )