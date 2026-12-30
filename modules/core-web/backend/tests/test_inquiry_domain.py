from datetime import UTC, datetime
from uuid import uuid4

import pytest

from da_core.errors import ApiFailure
from da_core.inquiry_domain import InquirySnapshot, transition, visible
from da_core.orders_domain import Actor


def test_inquiry_scope_and_explicit_transitions() -> None:
    uid = uuid4()
    customer = Actor(uid, "client", frozenset({"inquiries.read", "inquiries.write"}))
    other = Actor(uuid4(), "client", customer.permissions)
    staff = Actor(uuid4(), "employee", frozenset({"inquiries.read", "inquiries.triage"}))
    unassigned = Actor(uuid4(), "administrator", frozenset({"inquiries.read"}))
    now = datetime.now(UTC)
    item = InquirySnapshot(
        id=uuid4(),
        customer_id=uid,
        assignee_id=None,
        title="Вопрос",
        text="Макет",
        state="new",
        linked_order_id=None,
        revision=1,
        created_at=now,
        updated_at=now,
    )
    assert visible(customer, item)
    assert not visible(other, item)
    assert visible(staff, item)
    assert not visible(unassigned, item)
    assert transition(staff, item, "accept") == "accepted"
    with pytest.raises(ApiFailure):
        transition(customer, item, "link", linked_order=uuid4())
    accepted = item.model_copy(update={"state": "accepted", "assignee_id": staff.id})
    assert transition(staff, accepted, "clarify", text="Уточните размер") == "awaiting_customer"
    assert transition(staff, accepted, "link", linked_order=uuid4()) == "linked"
    another_staff = Actor(uuid4(), "employee", staff.permissions)
    assert not visible(another_staff, accepted)
    waiting = accepted.model_copy(update={"state": "awaiting_customer"})
    assert transition(customer, waiting, "reply", text="Размер А4") == "accepted"
    with pytest.raises(ApiFailure):
        transition(customer, waiting, "reply", text=" ")
    with pytest.raises(ApiFailure):
        transition(staff, accepted, "reject")
