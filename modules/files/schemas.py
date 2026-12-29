"""Pydantic-схемы модуля B. Соответствуют components.schemas из contracts/openapi.yaml."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


# UploadInput (запрос POST /uploads)
class UploadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    mediaType: str | None = Field(default=None, max_length=255)
    size: int = Field(ge=5000, le=5_000_000_000)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    orderId: UUID | None = None
    fileId: UUID | None = None
    visibility: Literal["internal", "external"]
    source: Literal["local", "email", "messenger", "usb", "shared_folder"]


# Upload (ответ)
class Upload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    offset: int = Field(ge=0, le=5_000_000_000)
    size: int = Field(ge=5000, le=5_000_000_000)
    state: Literal["pending", "complete", "cancelled", "failed"]
    fileId: UUID | None = None
    versionId: UUID | None = None
    maxChunkSize: int = Field(ge=1, le=8_388_608)
    expiresAt: datetime


# Error (соответствует схеме Error из контракта)
class ErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str | None = None
    reason: str


class Error(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    requestId: UUID
    details: list[ErrorDetail] | None = None

# UploadOffsetConflict (409 при неверном Upload-Offset)
class UploadOffsetConflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal["UPLOAD_OFFSET_MISMATCH"]
    message: str
    requestId: UUID
    offset: int = Field(ge=0, le=5_000_000_000)

# Version (соответствует схеме Version из контракта)
class Version(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    fileId: UUID
    number: int = Field(ge=1)
    name: str
    mediaType: str | None = None
    size: int = Field(ge=5000, le=5_000_000_000)
    sha256: str
    authorId: UUID | None = None
    createdAt: datetime
    source: Literal["local", "email", "messenger", "usb", "shared_folder"]
    visibility: Literal["internal", "external"]


# File (соответствует схеме File из контракта)
class File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    orderId: UUID | None = None
    deleted: bool
    currentVersion: Version


# FilePage — страница списка файлов
class FilePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: list[File]
    totalItems: int = Field(ge=0)
    page: int = Field(ge=1)
    pageSize: int = Field(ge=1, le=100)


class VersionPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: list[Version]
    totalItems: int = Field(ge=0)
    page: int = Field(ge=1)
    pageSize: int = Field(ge=1, le=100)

