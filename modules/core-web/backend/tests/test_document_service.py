"""Orchestration tests use a fixture port, never a production transport."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from da_core.document_service import (
    DocumentDraft,
    DocumentService,
    DocumentSnapshot,
    UnknownPinResult,
)
from da_core.errors import ApiFailure
from da_core.materials_domain import DocumentIntent, DocumentVisibility, PinReceipt
from da_core.orders_domain import Actor


def test_unknown_pin_is_reconciled_without_duplicate_write(monkeypatch) -> None:
    actor = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.documents.read",
                "orders.documents.manage",
                "orders.internal.read",
            }
        ),
    )
    intent = DocumentIntent(
        id=uuid4(),
        order_id=uuid4(),
        file_id=uuid4(),
        version_id=uuid4(),
        category="working",
        visibility=DocumentVisibility(audiences={"internal"}),
    )
    pending = DocumentSnapshot(intent=intent, revision=1, created_by=actor.id, replaces_id=None)
    draft = DocumentDraft(
        file_id=intent.file_id,
        version_id=intent.version_id,
        category="working",
        visibility=intent.visibility,
    )
    receipt = PinReceipt(
        link_id=intent.id,
        file_id=intent.file_id,
        version_id=intent.version_id,
        size=5000,
        sha256="f" * 64,
        ready=True,
        visibility="internal",
        name="fixture",
    )
    port = AsyncMock()
    port.pin.side_effect = UnknownPinResult()
    port.lookup_pin.return_value = receipt
    identity = AsyncMock(return_value=actor)
    service = DocumentService(None, lambda: datetime.now(UTC), port, identity)
    monkeypatch.setattr(service, "reserve_link", AsyncMock(return_value=pending))
    monkeypatch.setattr(service, "pending_for_actor", AsyncMock(return_value=pending))
    confirmed = pending.model_copy(update={"revision": 2})
    confirm = AsyncMock(return_value=confirmed)
    monkeypatch.setattr(service, "_confirm", confirm)
    correlation = uuid4()

    async def scenario() -> None:
        result = await service.attach(
            actor, intent.order_id, draft, "fixture-00000001", correlation, "fixture"
        )
        assert result == pending
        assert confirm.await_count == 0
        assert (
            await service.reconcile(actor, intent.order_id, intent.id, correlation, "fixture")
            == confirmed
        )
        assert port.pin.await_count == 1
        assert port.lookup_pin.await_count == 1
        confirm.assert_awaited_once_with(actor, pending, receipt, correlation)

    asyncio.run(scenario())


def test_permission_revoked_after_storage_pin_cannot_activate(monkeypatch) -> None:
    actor = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.documents.read",
                "orders.documents.manage",
                "orders.internal.read",
            }
        ),
    )
    intent = DocumentIntent(
        id=uuid4(),
        order_id=uuid4(),
        file_id=uuid4(),
        version_id=uuid4(),
        category="working",
        visibility=DocumentVisibility(audiences={"internal"}),
    )
    pending = DocumentSnapshot(intent=intent, revision=1, created_by=actor.id, replaces_id=None)
    draft = DocumentDraft(
        file_id=intent.file_id,
        version_id=intent.version_id,
        category="working",
        visibility=intent.visibility,
    )
    receipt = PinReceipt(
        link_id=intent.id,
        file_id=intent.file_id,
        version_id=intent.version_id,
        size=5000,
        sha256="f" * 64,
        ready=True,
        visibility="internal",
        name="fixture",
    )
    port = AsyncMock()
    port.pin.return_value = receipt
    identity = AsyncMock(side_effect=[actor, Actor(actor.id, actor.kind, frozenset())])
    service = DocumentService(None, lambda: datetime.now(UTC), port, identity)
    monkeypatch.setattr(service, "reserve_link", AsyncMock(return_value=pending))
    confirm = AsyncMock()
    monkeypatch.setattr(service, "_confirm", confirm)

    async def scenario() -> None:
        with pytest.raises(ApiFailure) as error:
            await service.attach(
                actor, intent.order_id, draft, "fixture-00000001", uuid4(), "fixture"
            )
        assert error.value.status == 403
        assert port.pin.await_count == 1
        assert confirm.await_count == 0

    asyncio.run(scenario())
