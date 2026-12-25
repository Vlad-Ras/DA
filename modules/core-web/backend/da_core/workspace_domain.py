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
    if kind in {"stage.assign", "stage.deadline.update", "stage.overdue"}:
        return "orders.internal.read"
    return None


def audience_allowed(actor: Actor, audience: Audience, kind: str) -> bool:
    permission = source_permission(kind)
    if not permission or not {permission, "orders.read", "notifications.read"} <= actor.permissions:
        return False
    if actor.internal:
        return actor.full_view and audience == "internal"
    if actor.kind == "client":
        return audience == "client" and not kind.startswith("stage.")
    return False  # Actual partner task authorization is a separate integration.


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
