from datetime import UTC, datetime
from uuid import uuid4

import pytest

from da_core.errors import ApiFailure
from da_core.orders_domain import Actor
from da_core.partner_domain import PartnerTaskSnapshot, task_visible, transition


def test_partner_state_matrix_and_task_scope() -> None:
    uid = uuid4()
    partner = Actor(
        uid, "partner", frozenset({"orders.partner_tasks.read", "orders.partner_tasks.execute"})
    )
    other = Actor(uuid4(), "partner", partner.permissions)
    staff = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.internal.read",
                "orders.partner_tasks.read",
                "orders.partner_tasks.manage",
            }
        ),
    )
    now = datetime.now(UTC)
    task = PartnerTaskSnapshot(
        id=uuid4(),
        order_id=uuid4(),
        partner_id=uid,
        title="Fixture task",
        state="assigned",
        revision=1,
        created_by=staff.id,
        created_at=now,
        updated_at=now,
    )
    assert task_visible(partner, task, member=True)
    assert not task_visible(other, task, member=True)
    assert not task_visible(partner, task, member=False)
    assert transition(partner, task, "accept", member=True) == "accepted"
    with pytest.raises(ApiFailure):
        transition(other, task, "accept", member=True)
    accepted = task.model_copy(update={"state": "accepted"})
    with pytest.raises(ApiFailure):
        transition(partner, accepted, "submit", member=True)
    assert transition(partner, accepted, "submit", member=True, verified_result=True) == "submitted"
    submitted = task.model_copy(update={"state": "submitted"})
    with pytest.raises(ApiFailure):
        transition(partner, submitted, "review.complete", member=True)
    assert transition(staff, submitted, "review.complete", member=True) == "completed"
    assert (
        transition(staff, submitted, "review.rework", member=True, reason="Проверить") == "rework"
    )
    assert transition(staff, submitted, "withdraw", member=True, reason="Отзыв") == "withdrawn"
    withdrawn = task.model_copy(update={"state": "withdrawn"})
    assert not task_visible(partner, withdrawn, member=True)
    assert task_visible(staff, withdrawn, member=True)
