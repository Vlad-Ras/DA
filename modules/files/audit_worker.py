"""Фоновый воркер доставки audit_outbox → D /internal/v1/audit (B-16).

In-process, запускается в FastAPI lifespan. Каждые 30 сек читает батч
неотправленных событий, шлёт в D POST /internal/v1/audit с X-Service-Token.
Успех (200/201) → delivered_at; ошибка → attempts += 1, last_error, повтор
на следующем цикле. D дедуплицирует по (service, eventId).

actorId в теле не передаётся (D определяет по Bearer; у воркера Bearer нет —
события идут как фоновые service-only, actorId=null).
TODO: согласовать с D способ передачи actorId для не-A модулей.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from files.config import settings
from files.db import SessionLocal
from files.models import AuditOutbox

BATCH_SIZE = 100
POLL_INTERVAL_SEC = 30
D_TIMEOUT_SEC = 5.0


async def process_outbox_batch() -> int:
    delivered = 0
    with SessionLocal() as db:
        rows = db.execute(
            select(AuditOutbox)
            .where(AuditOutbox.delivered_at.is_(None))
            .order_by(AuditOutbox.created_at.asc())
            .limit(BATCH_SIZE)
        ).scalars().all()
        if not rows:
            return 0

        for row in rows:
            payload = row.payload or {}
            object_type = payload.get("objectType")
            action = payload.get("action")
            if not object_type or not action:
                row.attempts += 1
                row.last_error = "invalid payload: missing objectType or action"
                continue

            body = {
                "eventId": str(row.event_id),
                "objectType": object_type,
                "objectId": payload.get("objectId"),
                "action": action,
                "result": payload.get("result", "success"),
            }
            try:
                async with httpx.AsyncClient(timeout=D_TIMEOUT_SEC) as client:
                    resp = await client.post(
                        f"{settings.da_auth_url}/internal/v1/audit",
                        json=body,
                        headers={"X-Service-Token": settings.da_internal_token},
                    )
            except httpx.HTTPError as exc:
                row.attempts += 1
                row.last_error = f"network error: {str(exc)[:200]}"
                continue

            if resp.status_code in (200, 201):
                row.delivered_at = datetime.now(timezone.utc)
                row.attempts += 1
                delivered += 1
            else:
                row.attempts += 1
                row.last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"

        db.commit()
    return delivered


async def audit_worker_loop() -> None:
    while True:
        try:
            n = await process_outbox_batch()
            if n > 0:
                print(f"[audit-worker] delivered {n} events", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[audit-worker] error: {exc}", flush=True)
        await asyncio.sleep(POLL_INTERVAL_SEC)