"""Client inquiries before orders; scope and explicit transition rules."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from da_core.errors import ApiFailure, forbidden
from da_core.orders_domain import Actor, invalid

InquiryState = Literal["new", "accepted", "awaiting_customer", "rejected", "linked"]
InquiryAction = Literal["accept", "reject", "clarify", "reply", "link"]
InquiryTitle = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=256, pattern=r"\S")
]
InquiryText = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=10000, pattern=r"\S")
]


class InquiryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    title: InquiryTitle
    text: InquiryText


class InquirySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    customer_id: UUID
    assignee_id: UUID | None
    title: InquiryTitle
    text: InquiryText
    state: InquiryState
    linked_order_id: UUID | None
    revision: Annotated[int, Field(ge=1)]
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def tag(self) -> str:
        return f'"{self.id}:{self.revision}"'


def visible(actor: Actor, inquiry: InquirySnapshot) -> bool:
    if "inquiries.read" not in actor.permissions:
        return False
    if actor.kind == "client":
        return inquiry.customer_id == actor.id
    if actor.internal:
        return (
            "inquiries.manage_all" in actor.permissions
            or inquiry.assignee_id == actor.id
            or inquiry.assignee_id is None
            and "inquiries.triage" in actor.permissions
        )
    return False


STAFF: dict[tuple[InquiryState, InquiryAction], InquiryState] = {
    ("new", "accept"): "accepted",
    ("new", "reject"): "rejected",
    ("accepted", "reject"): "rejected",
    ("awaiting_customer", "reject"): "rejected",
    ("new", "clarify"): "awaiting_customer",
    ("accepted", "clarify"): "awaiting_customer",
    ("accepted", "link"): "linked",
}


def transition(
    actor: Actor,
    inquiry: InquirySnapshot,
    action: InquiryAction,
    text: str | None = None,
    linked_order: UUID | None = None,
) -> InquiryState:
    if not visible(actor, inquiry):
        raise forbidden()
    if actor.internal:
        if not {"inquiries.triage", "inquiries.manage_all"}.intersection(actor.permissions):
            raise forbidden()
        result = STAFF.get((inquiry.state, action))
    else:
        actor.require("inquiries.write")
        result = "accepted" if action == "reply" and inquiry.state == "awaiting_customer" else None
    if result is None:
        raise ApiFailure(
            409, "INQUIRY_TRANSITION_CONFLICT", "Действие недоступно в текущем состоянии"
        )
    if action in ("reject", "clarify", "reply") and (not text or not text.strip()):
        raise invalid("Введите непустое сообщение")
    if text is not None and (not text.strip() or len(text) > 10000):
        raise invalid("Сообщение должно содержать от 1 до 10000 символов")
    if (action == "link") != (linked_order is not None):
        raise invalid("Заказ указывается только при явной связи")
    return result
