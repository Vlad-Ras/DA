"""Pure partner task rules; never infer work access from order membership alone."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from da_core.errors import ApiFailure, forbidden
from da_core.orders_domain import Actor, invalid

TaskState = Literal[
    "assigned", "accepted", "declined", "submitted", "rework", "completed", "withdrawn"
]
TaskAction = Literal["accept", "decline", "submit", "review.complete", "review.rework", "withdraw"]
Title = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256, pattern=r"\S")]
Instructions = Annotated[str, StringConstraints(strict=True, max_length=10000)]
Reason = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=4000, pattern=r"\S")
]


class PartnerTaskDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    partner_id: UUID
    stage_id: UUID | None = None
    title: Title
    instructions: Instructions = ""
    requires_material: StrictBool = True
    deadline_at: AwareDatetime | None = None
    deadline_date: date | None = None

    @model_validator(mode="after")
    def deadline(self) -> "PartnerTaskDraft":
        if self.deadline_at is not None and self.deadline_date is not None:
            raise ValueError("Укажите один вид срока")
        return self


class PartnerTaskSnapshot(PartnerTaskDraft):
    id: UUID
    order_id: UUID
    state: TaskState
    revision: Annotated[int, Field(ge=1)]
    created_by: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def tag(self) -> str:
        return f'"{self.id}:{self.revision}"'


PARTNER_TRANSITIONS: dict[tuple[TaskState, TaskAction], TaskState] = {
    ("assigned", "accept"): "accepted",
    ("rework", "accept"): "accepted",
    ("assigned", "decline"): "declined",
    ("accepted", "decline"): "declined",
    ("rework", "decline"): "declined",
    ("accepted", "submit"): "submitted",
}
STAFF_TRANSITIONS: dict[tuple[TaskState, TaskAction], TaskState] = {
    ("submitted", "review.complete"): "completed",
    ("submitted", "review.rework"): "rework",
    ("assigned", "withdraw"): "withdrawn",
    ("accepted", "withdraw"): "withdrawn",
    ("declined", "withdraw"): "withdrawn",
    ("submitted", "withdraw"): "withdrawn",
    ("rework", "withdraw"): "withdrawn",
    ("completed", "withdraw"): "withdrawn",
}


def task_visible(actor: Actor, task: PartnerTaskSnapshot, *, member: bool) -> bool:
    if not member or "orders.partner_tasks.read" not in actor.permissions:
        return False
    if actor.internal:
        return actor.full_view
    return actor.kind == "partner" and actor.id == task.partner_id and task.state != "withdrawn"


def transition(
    actor: Actor,
    task: PartnerTaskSnapshot,
    action: TaskAction,
    *,
    member: bool,
    reason: str | None = None,
    verified_result: bool = False,
) -> TaskState:
    if not task_visible(actor, task, member=member):
        raise forbidden()
    if actor.internal:
        actor.require("orders.partner_tasks.manage", internal=True)
        allowed = STAFF_TRANSITIONS
    else:
        actor.require("orders.partner_tasks.execute")
        allowed = PARTNER_TRANSITIONS
    next_state = allowed.get((task.state, action))
    if next_state is None:
        raise ApiFailure(409, "TASK_TRANSITION_CONFLICT", "Действие недоступно в текущем состоянии")
    if action in ("decline", "review.rework", "withdraw") and (not reason or not reason.strip()):
        raise invalid("Укажите причину")
    if reason is not None and len(reason) > 4000:
        raise invalid("Слишком длинная причина")
    if action == "submit" and not verified_result:
        raise ApiFailure(409, "TASK_RESULT_NOT_READY", "Результат ещё не закреплён")
    return next_state
