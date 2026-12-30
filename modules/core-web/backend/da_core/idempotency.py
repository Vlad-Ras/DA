"""Shared order/template transaction reservation using the existing unique key table."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from da_core.errors import ApiFailure
from da_core.models import idempotency
from da_core.orders_domain import Actor, invalid


@dataclass(frozen=True)
class Reservation[T: BaseModel]:
    operation: str
    key_digest: str
    payload_digest: str
    prior: T | None


async def reserve[T: BaseModel](
    conn: AsyncConnection,
    actor: Actor,
    operation: str,
    key: str,
    payload: Mapping[str, object],
    response_model: type[T],
) -> Reservation[T]:
    if len(key) < 16 or len(key) > 128 or not key.strip():
        raise invalid("Некорректный ключ операции")
    digest = hashlib.sha256(key.encode()).hexdigest()
    try:
        request_hash = hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
    except (TypeError, ValueError):
        raise invalid("Некорректные данные запроса") from None
    lock = int.from_bytes(
        hashlib.sha256(f"{actor.id}:{operation}:{digest}".encode()).digest()[:8], "big", signed=True
    )
    acquired = await conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock})
    if not acquired:
        raise ApiFailure(409, "REQUEST_IN_PROGRESS", "Запрос ещё выполняется")
    row = (
        (
            await conn.execute(
                select(idempotency).where(
                    idempotency.c.actor_id == actor.id,
                    idempotency.c.operation == operation,
                    idempotency.c.key_hash == digest,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    previous = None
    if row is not None:
        if row["request_hash"] != request_hash:
            raise ApiFailure(422, "IDEMPOTENCY_CONFLICT", "Ключ использован для другого запроса")
        previous = response_model.model_validate(row["response"])
    return Reservation(operation, digest, request_hash, previous)
