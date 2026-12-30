"""Pure M5 invariants: audiences, physical receipts and exact version approvals."""

from uuid import uuid4

import pytest

from da_core.errors import ApiFailure
from da_core.materials_domain import (
    ApprovalDecision,
    DiscussionScope,
    DocumentIntent,
    DocumentVisibility,
    PinReceipt,
    approval_satisfied,
    attachment_visible,
    can_see_discussion,
    confirm_pin,
    reference_protected,
)
from da_core.orders_domain import Actor


def test_separate_partner_audiences_default_deny() -> None:
    a, b = uuid4(), uuid4()
    partner_a = Actor(a, "partner", frozenset({"comments.read"}))
    partner_b = Actor(b, "partner", frozenset({"comments.read"}))
    client = Actor(uuid4(), "client", frozenset({"comments.read"}))
    employee = Actor(uuid4(), "employee", frozenset({"comments.read", "orders.internal.read"}))
    scope = DiscussionScope(audience="partner", partner_id=a, partner_task_id=uuid4())
    assert not can_see_discussion(partner_a, scope, partner_task_access=False)
    assert can_see_discussion(partner_a, scope, partner_task_access=True)
    assert not can_see_discussion(partner_b, scope, partner_task_access=True)
    assert not can_see_discussion(client, scope, partner_task_access=True)
    assert can_see_discussion(employee, scope, partner_task_access=False)
    assert can_see_discussion(client, DiscussionScope(audience="client"), partner_task_access=False)
    assert not can_see_discussion(
        client, DiscussionScope(audience="internal"), partner_task_access=False
    )


def test_attachment_audience_must_match_all_recipients() -> None:
    a, b = uuid4(), uuid4()
    visibility = DocumentVisibility(audiences={"internal", "partner"}, partner_id=a)
    assert attachment_visible(visibility, DiscussionScope(audience="internal"))
    assert attachment_visible(visibility, DiscussionScope(audience="partner", partner_id=a))
    assert not attachment_visible(visibility, DiscussionScope(audience="partner", partner_id=b))
    assert not attachment_visible(visibility, DiscussionScope(audience="client"))


def example_intent() -> DocumentIntent:
    return DocumentIntent(
        id=uuid4(),
        order_id=uuid4(),
        stage_id=uuid4(),
        file_id=uuid4(),
        version_id=uuid4(),
        category="initial",
        required=True,
        visibility=DocumentVisibility(audiences={"internal"}),
        approval_mode="both",
    )


def test_only_exact_ready_pin_activates_and_unknown_stays_protected() -> None:
    link = example_intent()
    assert link.state == "pending" and reference_protected(link.state)
    receipt = PinReceipt(
        link_id=link.id,
        file_id=link.file_id,
        version_id=link.version_id,
        size=10500,
        sha256="a" * 64,
        ready=True,
        visibility="internal",
        name="Макет.pdf",
    )
    active = confirm_pin(link, receipt)
    assert (
        active.state == "active" and active.sha256 == receipt.sha256 and active.size == receipt.size
    )
    assert confirm_pin(active, receipt) == active
    for changes in (
        {"link_id": uuid4()},
        {"file_id": uuid4()},
        {"version_id": uuid4()},
        {"ready": False},
    ):
        with pytest.raises(ApiFailure):
            confirm_pin(link, receipt.model_copy(update=changes))
        assert link.state == "pending"
    assert reference_protected("retired")  # History and previous approvals remain protected.
    assert not reference_protected("cancelled")


def test_approval_is_specific_to_link_and_version() -> None:
    intent = example_intent()
    employee, client = uuid4(), uuid4()

    def decision(role, who, rev, accept=True, version=None):
        return ApprovalDecision(
            link_id=intent.id,
            version_id=version or intent.version_id,
            actor_id=who,
            role=role,
            revision=rev,
            decision="approved" if accept else "rejected",
        )

    first = decision("employee", employee, 1)
    second = decision("client", client, 2)
    assert not approval_satisfied("both", intent.id, intent.version_id, [first])
    assert approval_satisfied("both", intent.id, intent.version_id, [first, second])
    assert not approval_satisfied(
        "both",
        intent.id,
        intent.version_id,
        [first, second, decision("employee", employee, 3, False)],
    )
    assert approval_satisfied("employee", intent.id, intent.version_id, [first])
    assert not approval_satisfied("client", intent.id, intent.version_id, [first])
    assert approval_satisfied("none", intent.id, intent.version_id, [])
    assert not approval_satisfied("both", intent.id, uuid4(), [first, second])
    assert not approval_satisfied("both", uuid4(), intent.version_id, [first, second])
