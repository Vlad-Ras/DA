"""At-least-once delivery of immutable transaction facts to D."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from da_core.auth import AuthClient
from da_core.errors import ApiFailure
from da_core.models import outbox

log = logging.getLogger(__name__)


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    eventId: UUID
    auditId: UUID
    actorId: UUID
    occurredAt: AwareDatetime
    correlationId: UUID
    service: Literal["core-web"]


async def dispatch_once(
    engine: AsyncEngine,
    auth: AuthClient,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether a due row was handled. Failure never removes the row."""
    if not auth.service_token or not auth.url:
        return False
    current = now or datetime.now(UTC)
    async with engine.begin() as conn:
        row = (
            (
                await conn.execute(
                    select(outbox)
                    .where(
                        outbox.c.delivered_at.is_(None),
                        outbox.c.next_attempt_at <= current,
                    )
                    .order_by(outbox.c.next_attempt_at, outbox.c.event_id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return False
        payload = {
            "eventId": str(row["event_id"]),
            "actorId": str(row["actor_id"]),
            "occurredAt": row["occurred_at"].astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "correlationId": str(row["correlation_id"]),
            "objectType": row["object_type"],
            "objectId": str(row["object_id"]),
            "action": row["action"],
            "result": row["result"],
        }
        accepted = False
        failure = "D_UNAVAILABLE"
        try:
            async with auth.service_client() as client:
                response = await client.post(
                    "/internal/v1/audit/events",
                    headers=auth.service_headers,
                    json=payload,
                )
                failure = f"D_HTTP_{response.status_code}"
                if response.status_code in (200, 201):
                    failure = "ACK_MISMATCH"
                    receipt = Receipt.model_validate_json(response.content)
                    accepted = (
                        receipt.eventId == row["event_id"]
                        and receipt.actorId == row["actor_id"]
                        and receipt.occurredAt == row["occurred_at"]
                        and receipt.correlationId == row["correlation_id"]
                    )
        except (ValidationError, ValueError):
            failure = "INVALID_RECEIPT"
        except (httpx.HTTPError, ApiFailure):
            failure = "D_UNAVAILABLE"
        attempts = min(row["attempts"] + 1, 2**31 - 1)
        if accepted:
            await conn.execute(
                update(outbox)
                .where(outbox.c.event_id == row["event_id"])
                .values(
                    delivered_at=current,
                    attempts=attempts,
                    last_error=None,
                )
            )
        else:
            # Retry forever with a bounded delay; immutable facts are retained.
            delay = min(300, 2 ** min(attempts, 9))
            await conn.execute(
                update(outbox)
                .where(outbox.c.event_id == row["event_id"])
                .values(
                    next_attempt_at=current + timedelta(seconds=delay),
                    attempts=attempts,
                    last_error=failure,
                )
            )
    return True


async def deliver_loop(engine: AsyncEngine, auth: AuthClient) -> None:
    while True:
        try:
            handled = await dispatch_once(engine, auth)
        except Exception:
            # Only generic diagnostics; never log tokens, event content or SQL values.
            log.warning("Audit delivery temporarily unavailable")
            handled = False
        # A failed D can never monopolize the CPU, and DB access is bounded.
        await asyncio.sleep(0.25 if handled else 3.0)
