"""Pure role and personalization constraints (not API contracts)."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from da_core.orders_domain import Actor
from da_core.workspace_domain import BLOCKS, WorkspacePreferences, audience_allowed


def test_preference_normalization_does_not_allow_new_keys_or_duplicate_blocks() -> None:
    result = WorkspacePreferences(order=("history",), collapsed=("overview",))
    assert result.order[0] == "history"
    assert set(result.order) == set(BLOCKS)
    assert result.collapsed == ("overview",)
    with pytest.raises(ValidationError):
        WorkspacePreferences(order=("history", "history"))
    with pytest.raises(ValidationError):
        WorkspacePreferences.model_validate({"userId": str(uuid4())})
    with pytest.raises(ValidationError):
        WorkspacePreferences.model_validate({"collapsed": ["security-admin"]})


def test_notification_visibility_requires_current_source_permission_and_scope() -> None:
    base = frozenset({"orders.read", "notifications.read", "comments.read"})
    client = Actor(uuid4(), "client", base)
    staff = Actor(uuid4(), "employee", base | {"orders.internal.read"})
    assert audience_allowed(client, "client", "comment.create")
    assert not audience_allowed(client, "internal", "comment.create")
    assert not audience_allowed(client, "partner", "comment.create")
    assert not audience_allowed(
        Actor(client.id, "client", base - {"comments.read"}), "client", "comment.create"
    )
    assert not audience_allowed(client, "client", "unknown.event")
    assert audience_allowed(staff, "internal", "stage.assign")
    assert not audience_allowed(Actor(staff.id, "employee", base), "internal", "comment.create")
    assert not audience_allowed(Actor(uuid4(), "partner", base), "partner", "comment.create")


def test_calendar_deadline_uses_organization_timezone() -> None:
    from datetime import UTC, date, datetime
    from zoneinfo import ZoneInfo

    from da_core.workspace_domain import deadline_overdue

    tz = ZoneInfo("Europe/Moscow")
    before = datetime(2026, 12, 25, 20, 59, tzinfo=UTC)
    after = datetime(2026, 12, 25, 21, 0, tzinfo=UTC)
    assert not deadline_overdue(before, tz, None, date(2026, 12, 25))
    assert deadline_overdue(after, tz, None, date(2026, 12, 25))
    assert not deadline_overdue(before, tz, before, None)
    assert deadline_overdue(after, tz, before, None)


def test_order_notices_do_not_expose_internal_assignments_or_partner_orders() -> None:
    common = frozenset({"orders.read", "notifications.read"})
    staff = Actor(uuid4(), "employee", common | {"orders.internal.read"})
    client = Actor(uuid4(), "client", common)
    partner = Actor(uuid4(), "partner", common | {"orders.partner_tasks.read"})
    assert audience_allowed(staff, "internal", "order.assignment.update")
    assert not audience_allowed(client, "client", "order.assignment.update")
    for kind in ("order.deadline.update", "order.overdue"):
        assert audience_allowed(staff, "internal", kind)
        assert audience_allowed(client, "client", kind)
        assert not audience_allowed(partner, "partner", kind)
        assert not audience_allowed(
            Actor(client.id, client.kind, common - {"orders.read"}), "client", kind
        )
