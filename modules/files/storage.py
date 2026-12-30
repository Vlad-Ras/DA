"""Локальный storage backend. Ключи генерирует сервер, пользовательские пути не используются."""
from __future__ import annotations

import os
from pathlib import Path
from typing import BinaryIO, Iterator

from files.config import settings

# Разделяем на области: временные загрузки и постоянные объекты.
UPLOADS_PREFIX = "uploads"
PERMANENT_PREFIX = "permanent"


class StorageError(Exception):
    pass


def _root() -> Path:
    return Path(settings.da_files_root)


def _resolve_safe(key: str) -> Path:
    """Валидирует ключ и возвращает абсолютный путь внутри root.

    Запрещает: пустой ключ, абсолютные пути, '..', выход из root через симлинки.
    """
    if not key or key.startswith("/") or key.startswith("\\"):
        raise StorageError(f"invalid key: {key!r}")
    parts = key.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise StorageError(f"invalid key segment: {key!r}")
    root = _root().resolve()
    p = (root / key).resolve()
    # Проверка, что путь не вылез за пределы root (симлинки и т.п.)
    try:
        p.relative_to(root)
    except ValueError:
        raise StorageError(f"key escapes root: {key!r}")
    return p


def upload_key(session_id: str) -> str:
    return f"{UPLOADS_PREFIX}/{session_id}"


def permanent_key(version_id: str) -> str:
    return f"{PERMANENT_PREFIX}/{version_id}"


def exists(key: str) -> bool:
    return _resolve_safe(key).is_file()


def size(key: str) -> int:
    p = _resolve_safe(key)
    try:
        return p.stat().st_size
    except FileNotFoundError:
        raise StorageError(f"object not found: {key!r}")


def delete(key: str) -> None:
    p = _resolve_safe(key)
    try:
        p.unlink()
    except FileNotFoundError:
        # идемпотентно
        return


def write_stream(key: str, stream: BinaryIO, chunk_size: int = 1024 * 1024) -> int:
    """Потоково пишет stream в файл. Возвращает число записанных байт.

    Не атомарно — для атомарной публикации используется move_to_permanent().
    """
    p = _resolve_safe(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with p.open("wb") as out:
        while True:
            buf = stream.read(chunk_size)
            if not buf:
                break
            out.write(buf)
            written += len(buf)
    return written


def iter_file(key: str, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    """Потоковое чтение для отдачи клиенту (Range-запросы обрабатываются выше)."""
    p = _resolve_safe(key)
    if not p.is_file():
        raise StorageError(f"object not found: {key!r}")
    with p.open("rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            yield buf


def move(src_key: str, dst_key: str) -> None:
    """Атомарно переименовывает объект (в пределах одной ФС)."""
    src = _resolve_safe(src_key)
    dst = _resolve_safe(dst_key)
    if not src.is_file():
        raise StorageError(f"source not found: {src_key!r}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # os.replace атомарен, если src и dst на одной ФС.
    os.replace(src, dst)

def iter_range(key: str, start: int, length: int, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    """Потоково читает length байт начиная с start."""
    p = _resolve_safe(key)
    if not p.is_file():
        raise StorageError(f"object not found: {key!r}")
    with p.open("rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            buf = f.read(min(chunk_size, remaining))
            if not buf:
                break
            yield buf
            remaining -= len(buf)