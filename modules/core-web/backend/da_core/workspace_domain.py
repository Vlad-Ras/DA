"""Private presentation settings and notification visibility rules."""

from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from da_core.materials_domain import Audience
from da_core.orders_domain import Actor

Block = Literal[
    "overview", "participants", "production", "materials", "discussions", "history", "related"
]
BLOCKS: tuple[Block, ...] = (
    "overview",
    "participants",
    "production",
    "materials",
    "discussions",
    "history",
    "related",
)


class WorkspacePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    order: Annotated[tuple[Block, ...], Field(max_length=len(BLOCKS))] = BLOCKS
    collapsed: Annotated[tuple[Block, ...], Field(max_length=len(BLOCKS))] = ()
    sidebar_collapsed: StrictBool = False

    @model_validator(mode="after")
    def normalize(self) -> "WorkspacePreferences":
        if len(set(self.order)) != len(self.order) or len(set(self.collapsed)) != len(
            self.collapsed
        ):
            raise ValueError("Раздел указан дважды")
        # A newly introduced block is appended; missing settings grant no permissions.
        object.__setattr__(
            self, "order", (*self.order, *(key for key in BLOCKS if key not in self.order))
        )
        return self


def source_permission(kind: str) -> str | None:
    if kind in {"comment.create", "comment.edit", "comment.delete"}:
        return "comments.read"
    if kind in {"document.approval", "document.confirm", "document.retire"}:
        return "orders.documents.read"
    if kind in {"order.assignment.update", "order.deadline.update", "order.overdue"}:
        return "orders.read"
    if kind in {"stage.assign", "stage.deadline.update", "stage.overdue"}:
        return "orders.internal.read"
    if kind in (
        "partner_task.assign",
        "partner_task.accept",
        "partner_task.decline",
        "partner_task.submit",
        "partner_task.review.complete",
        "partner_task.review.rework",
        "partner_task.deadline.update",
        "partner_task.update",
        "partner_task.overdue",
    ):
        return "orders.partner_tasks.read"
    if kind in (
        "inquiry.create",
        "inquiry.accept",
        "inquiry.reject",
        "inquiry.clarify",
        "inquiry.reply",
        "inquiry.link",
    ):
        return "inquiries.read"
    return None


def audience_allowed(actor: Actor, audience: Audience, kind: str) -> bool:
    permission = source_permission(kind)
    if not permission or not {permission, "notifications.read"} <= actor.permissions:
        return False
    if kind.startswith("inquiry."):
        return (actor.internal and audience == "internal") or (
            actor.kind == "client" and audience == "client"
        )
    if kind == "order.assignment.update":
        return actor.full_view and audience == "internal"
    if kind in {"order.deadline.update", "order.overdue"}:
        return (actor.internal and audience == "internal") or (
            actor.kind == "client" and audience == "client"
        )
    if actor.kind == "partner":
        return (
            audience == "partner"
            and "orders.partner_tasks.read" in actor.permissions
            and not kind.startswith("stage.")
        )
    if "orders.read" not in actor.permissions:
        return False
    if actor.internal:
        return actor.full_view and audience == "internal"
    return (
        actor.kind == "client"
        and audience == "client"
        and not kind.startswith(("stage.", "partner_task."))
    )


def deadline_overdue(
    now: datetime,
    timezone: ZoneInfo,
    deadline_at: datetime | None,
    deadline_date: date | None,
) -> bool:
    """A date is overdue only after the whole local calendar day has ended."""
    if deadline_at is not None:
        return now > deadline_at
    if deadline_date is not None:
        return now.astimezone(timezone).date() > deadline_date
    return False
