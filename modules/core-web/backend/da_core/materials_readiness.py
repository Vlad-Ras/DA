"""Dependent stage completion verifies current pinned physical versions and decisions."""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from da_core.document_service import FileStoragePort, UnknownPinResult, snapshot
from da_core.errors import ApiFailure
from da_core.material_models import document_approvals, document_links
from da_core.materials_domain import (
    ApprovalDecision,
    ApprovalMode,
    DocumentIntent,
    approval_satisfied,
    confirm_pin,
)


async def conditions_ready(
    conn: AsyncConnection,
    order_id: UUID,
    stage_id: UUID,
    readiness: Sequence[str],
    mode: ApprovalMode | None,
    storage: FileStoragePort,
) -> bool:
    if "materials" not in readiness and "approvals" not in readiness:
        return True
    if "approvals" in readiness and mode is None:
        raise ApiFailure(503, "READINESS_UNAVAILABLE", "Укажите режим согласования в процессе")
    if "materials" not in readiness and mode == "none":
        return True
    links = [
        snapshot(row).intent
        for row in (
            await conn.execute(
                select(document_links).where(
                    document_links.c.order_id == order_id,
                    document_links.c.stage_id == stage_id,
                    document_links.c.required.is_(True),
                    document_links.c.state.in_(("active", "pending")),
                )
            )
        ).mappings()
    ]
    if not links or any(link.state != "active" for link in links):
        return False
    if "approvals" in readiness and mode != "none":
        rows = (
            await conn.execute(
                select(document_approvals).where(
                    document_approvals.c.link_id.in_([i.id for i in links]),
                )
            )
        ).mappings()
        by_link: dict[UUID, list[ApprovalDecision]] = defaultdict(list)
        for row in rows:
            decision = ApprovalDecision.model_validate(
                {k: row[k] for k in ApprovalDecision.model_fields}
            )
            by_link[decision.link_id].append(decision)
        if any(
            link.approval_mode != mode
            or not approval_satisfied(
                link.approval_mode,
                link.id,
                link.version_id,
                by_link[link.id],
            )
            for link in links
        ):
            return False
    gate = asyncio.Semaphore(4)

    async def verify(i: DocumentIntent) -> bool:
        async with gate:
            receipt = await storage.lookup_pin(i)
            if receipt is None:
                return False
            try:
                confirm_pin(i, receipt)
            except ApiFailure as failure:
                if failure.status == 409:
                    return False
                raise
            return True

    try:
        async with asyncio.timeout(5):
            results = await asyncio.gather(*(verify(i) for i in links), return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            return all(results)
    except (TimeoutError, UnknownPinResult):
        raise ApiFailure(
            503, "READINESS_UNAVAILABLE", "Хранилище не подтвердило готовность материалов"
        ) from None
