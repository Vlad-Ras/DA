"""Pure graph rules shared by draft, published and order snapshots."""

from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from da_core.errors import ApiFailure
from da_core.orders_domain import FieldDefinition, invalid

StageName = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=128, pattern=r"\S")
]
ReadinessCondition = Literal["manual", "materials", "approvals"]
ApprovalMode = Literal["none", "employee", "client", "both"]


class StageSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    name: StageName
    external_status: StageName
    position: Annotated[StrictInt, Field(ge=0)]
    required: StrictBool = True
    dependencies: tuple[UUID, ...] = ()
    readiness: tuple[ReadinessCondition, ...] = ("manual",)
    approval_mode: ApprovalMode | None = None


class ProductionGraph:
    """Validated directed acyclic graph. Position is presentation, not a dependency."""

    def __init__(self, stages: Iterable[StageSpec]) -> None:
        self.stages = tuple(sorted(stages, key=lambda s: s.position))
        if not self.stages:
            raise invalid("Процесс должен содержать этапы")
        if [s.position for s in self.stages] != list(range(len(self.stages))):
            raise invalid("Позиции этапов должны быть уникальны и начинаться с нуля")
        self.by_id = {s.id: s for s in self.stages}
        if len(self.by_id) != len(self.stages):
            raise invalid("Идентификаторы этапов должны быть уникальны")
        successors: dict[UUID, set[UUID]] = defaultdict(set)
        indegree = {s.id: len(s.dependencies) for s in self.stages}
        for stage in self.stages:
            if len(set(stage.dependencies)) != len(stage.dependencies):
                raise invalid("Зависимость указана повторно")
            if len(stage.readiness) != len(set(stage.readiness)) or not stage.readiness:
                raise invalid("Условия готовности должны быть уникальны и непусты")
            for dependency in stage.dependencies:
                if dependency == stage.id or dependency not in self.by_id:
                    raise invalid("Некорректная зависимость этапа")
                successors[dependency].add(stage.id)
        roots = deque(stage.id for stage in self.stages if indegree[stage.id] == 0)
        visited = 0
        while roots:
            current = roots.popleft()
            visited += 1
            for successor in successors[current]:
                indegree[successor] -= 1
                if indegree[successor] == 0:
                    roots.append(successor)
        if visited != len(self.stages):
            raise invalid("Циклические зависимости запрещены")
        self.successors = dict(successors)

    def ready(self, satisfied: set[UUID]) -> set[UUID]:
        if not satisfied <= self.by_id.keys():
            raise invalid("Неизвестный этап")
        return {stage.id for stage in self.stages if set(stage.dependencies) <= satisfied}

    def descendants(self, stage_id: UUID) -> set[UUID]:
        if stage_id not in self.by_id:
            raise invalid("Неизвестный этап")
        result: set[UUID] = set()
        queue = deque(self.successors.get(stage_id, ()))
        while queue:
            node = queue.popleft()
            if node in result:
                continue
            result.add(node)
            queue.extend(self.successors.get(node, ()))
        return result


class WorkflowVersion(BaseModel):
    """Append-only published snapshot, independent of draft changes."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    workflow_id: UUID
    version: Annotated[StrictInt, Field(ge=1)]
    draft_revision: Annotated[StrictInt, Field(ge=1)]
    name: StageName
    published_at: AwareDatetime
    published_by: UUID
    stages: tuple[StageSpec, ...]
    field_definitions: tuple[FieldDefinition, ...]

    @model_validator(mode="after")
    def valid_graph(self) -> "WorkflowVersion":
        ProductionGraph(self.stages)
        return self

    @property
    def tag(self) -> str:
        # Publication advances the mutable template revision by one.
        return f'"{self.workflow_id}:{self.draft_revision + 1}"'

    @property
    def graph(self) -> ProductionGraph:
        return ProductionGraph(self.stages)


def is_overdue(deadline_at: datetime | None, *, now: datetime) -> bool:
    """Moment-based deadlines compare aware instants, never naive local time."""
    if deadline_at is None:
        return False
    if deadline_at.tzinfo is None or now.tzinfo is None:
        raise invalid("Срок и время проверки должны содержать часовой пояс")
    return now > deadline_at


# Contract 0.3 state/action table; only command handlers call these guards.
# Object permission, optimistic concurrency and stage locks are enforced by the service.
ORDER_TRANSITIONS = {
    ("draft", "start"): "active",
    ("active", "pause"): "paused",
    ("paused", "resume"): "active",
    ("active", "complete"): "completed",
    ("completed", "deliver"): "delivered",
    ("delivered", "reopen"): "active",
    ("draft", "cancel"): "cancelled",
    ("active", "cancel"): "cancelled",
    ("paused", "cancel"): "cancelled",
}
STAGE_TRANSITIONS = {
    ("ready", "start"): "in_progress",
    ("in_progress", "complete"): "completed",
    ("pending", "skip"): "skipped",
    ("ready", "skip"): "skipped",
    ("completed", "rework"): "ready",
}


def conflict(message: str) -> ApiFailure:
    return ApiFailure(409, "STATE_CONFLICT", message)


def reason_required(reason: str | None) -> None:
    if reason is None or not reason.strip() or len(reason) > 4000:
        raise invalid("Укажите причину действия")


def order_transition(
    state: str,
    action: str,
    *,
    has_version: bool = False,
    fields_ready: bool = False,
    required_ready: bool = False,
    selected_stage: bool = False,
    reason: str | None = None,
    blocked: bool = False,
    archived: bool = False,
) -> str:
    if blocked or archived:
        raise conflict("Заказ заблокирован или архивирован")
    result = ORDER_TRANSITIONS.get((state, action))
    if result is None:
        raise conflict("Недопустимый переход заказа")
    if action == "start" and not (has_version and fields_ready):
        raise conflict("Не назначен процесс либо обязательные поля не заполнены")
    if action == "complete" and not required_ready:
        raise conflict("Обязательные этапы ещё не завершены")
    if action in ("cancel", "reopen"):
        reason_required(reason)
    if action == "reopen" and not selected_stage:
        raise invalid("Укажите этап для доработки")
    return result


def stage_transition(
    state: str,
    action: str,
    *,
    accepted_owner: bool = False,
    dependencies_ready: bool = False,
    conditions_ready: bool = False,
    required: bool = True,
    reason: str | None = None,
) -> str:
    result = STAGE_TRANSITIONS.get((state, action))
    if result is None:
        raise conflict("Недопустимый переход этапа")
    if action in ("start", "complete") and not (accepted_owner and dependencies_ready):
        raise conflict("Этап не принят исполнителем либо зависимости не выполнены")
    if action == "complete" and not conditions_ready:
        raise conflict("Условия готовности этапа не выполнены")
    if action in ("skip", "rework"):
        reason_required(reason)
    if action == "skip" and required:
        raise conflict("Обязательный этап нельзя пропустить")
    return result


def claim_stage(
    state: str, actor: UUID, assignee: UUID | None, *, dependencies_ready: bool
) -> UUID:
    if state != "ready" or assignee is not None or not dependencies_ready:
        raise conflict("Этап не свободен либо ещё не готов")
    return actor
