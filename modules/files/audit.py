"""Запись событий в audit_outbox (B-16)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from files.models import AuditOutbox


def record_audit(
    db: Session,
    *,
    event_type: str,
    object_type: str,
    object_id: uuid.UUID | None,
    action: str,
    actor_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
    result: str = "success",
    extra: dict[str, Any] | None = None,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    payload: dict[str, Any] = {
        "eventId": str(event_id),
        "occurredAt": datetime.now(timezone.utc).isoformat(),
        "objectType": object_type,
        "objectId": str(object_id) if object_id else None,
        "action": action,
        "result": result,
        "actorId": str(actor_id) if actor_id else None,
        "correlationId": str(correlation_id) if correlation_id else None,
    }
    if extra:
        payload.update(extra)
    db.add(AuditOutbox(
        id=event_id, event_id=event_id, event_type=event_type, payload=payload,
    ))
    return event_id