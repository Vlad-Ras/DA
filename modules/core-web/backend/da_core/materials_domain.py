"""Contract-independent rules for immutable file versions and discussion audiences."""

from collections.abc import Iterable
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from da_core.errors import ApiFailure, forbidden
from da_core.orders_domain import Actor, invalid

Audience = Literal["internal", "client", "partner"]
Category = Literal["initial", "working", "partner", "final", "other"]
ApprovalMode = Literal["none", "employee", "client", "both"]
ApprovalRole = Literal["employee", "client"]
Decision = Literal["approved", "rejected"]
LinkState = Literal["pending", "active", "retired", "cancelled"]
Sha256 = Annotated[
    str, StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
]
ByteSize = Annotated[StrictInt, Field(ge=5000, le=5000000000)]
FileVisibility = Literal["internal", "external"]
FileName = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
GroupName = Annotated[str, StringConstraints(strict=True, max_length=128, pattern=r"\S")]


class DocumentVisibility(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    audiences: frozenset[Audience]
    partner_id: UUID | None = None
    partner_task_id: UUID | None = None

    @model_validator(mode="after")
    def consistent(self) -> "DocumentVisibility":
        if not self.audiences:
            raise ValueError("Укажите видимость документа")
        if ("partner" in self.audiences) != (self.partner_id is not None):
            raise ValueError("Для партнёрской области нужен один конкретный партнёр")
        if self.partner_task_id is not None and self.partner_id is None:
            raise ValueError("Задание требует партнёрскую область")
        return self


class DiscussionScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    audience: Audience
    partner_id: UUID | None = None
    partner_task_id: UUID | None = None
    stage_id: UUID | None = None

    @model_validator(mode="after")
    def consistent(self) -> "DiscussionScope":
        if (self.audience == "partner") != (self.partner_id is not None):
            raise ValueError("Для партнёрского обсуждения нужен конкретный партнёр")
        if self.partner_task_id is not None and self.partner_id is None:
            raise ValueError("Задание требует партнёрскую область")
        return self


def can_see_discussion(actor: Actor, scope: DiscussionScope, *, partner_task_access: bool) -> bool:
    """The transaction also checks object membership before calling this rule."""
    if actor.internal:
        return actor.full_view
    if actor.kind == "client":
        return scope.audience == "client"
    if actor.kind == "partner":
        return (
            scope.audience == "partner"
            and scope.partner_id == actor.id
            and scope.partner_task_id is not None
            and partner_task_access
        )
    return False


def can_see_document(
    actor: Actor, visibility: DocumentVisibility, *, partner_task_access: bool
) -> bool:
    if actor.internal:
        return actor.full_view and "internal" in visibility.audiences
    if actor.kind == "client":
        return "client" in visibility.audiences
    if actor.kind == "partner":
        return (
            "partner" in visibility.audiences
            and visibility.partner_id == actor.id
            and visibility.partner_task_id is not None
            and partner_task_access
        )
    return False


def attachment_visible(visibility: DocumentVisibility, scope: DiscussionScope) -> bool:
    """All intended recipients of the discussion must have document visibility."""
    return scope.audience in visibility.audiences and (
        scope.audience != "partner"
        or (
            visibility.partner_id == scope.partner_id
            and visibility.partner_task_id == scope.partner_task_id
        )
    )


class DocumentIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    order_id: UUID
    stage_id: UUID | None = None
    file_id: UUID
    version_id: UUID
    category: Category
    group: GroupName | None = None
    required: StrictBool = False
    visibility: DocumentVisibility
    approval_mode: ApprovalMode = "none"
    state: LinkState = "pending"
    sha256: Sha256 | None = None
    size: ByteSize | None = None
    file_visibility: FileVisibility | None = None
    name: FileName | None = None

    @model_validator(mode="after")
    def consistent(self) -> "DocumentIntent":
        if self.state in ("active", "retired") and (
            self.sha256 is None
            or self.size is None
            or self.file_visibility is None
            or self.name is None
        ):
            raise ValueError("Нет подтверждения версии")
        if self.state in ("pending", "cancelled") and (
            self.sha256 is not None
            or self.size is not None
            or self.file_visibility is not None
            or self.name is not None
        ):
            raise ValueError("Неподтверждённая версия не имеет квитанции")
        return self


class PinReceipt(BaseModel):
    """Only trusted B adapter may construct this from an authenticated response."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    link_id: UUID
    file_id: UUID
    version_id: UUID
    size: ByteSize
    sha256: Sha256
    ready: StrictBool
    visibility: FileVisibility
    name: FileName


def reference_protected(state: LinkState) -> bool:
    # Historical links stay protected even after unlink. Pending is protected
    # because the service may have committed the pin before losing its response.
    return state != "cancelled"


def confirm_pin(intent: DocumentIntent, receipt: PinReceipt) -> DocumentIntent:
    if (intent.id, intent.file_id, intent.version_id) != (
        receipt.link_id,
        receipt.file_id,
        receipt.version_id,
    ):
        raise ApiFailure(503, "FILE_RECEIPT_MISMATCH", "Хранилище не подтвердило требуемую версию")
    if not receipt.ready:
        raise ApiFailure(409, "FILE_NOT_READY", "Версия файла не готова")
    if intent.visibility.audiences - {"internal"} and receipt.visibility != "external":
        raise forbidden()
    if intent.state == "active":
        if (intent.size, intent.sha256, intent.file_visibility, intent.name) != (
            receipt.size,
            receipt.sha256,
            receipt.visibility,
            receipt.name,
        ):
            raise ApiFailure(
                503, "FILE_RECEIPT_MISMATCH", "Версия файла не совпадает с подтверждением"
            )
        return intent
    if intent.state != "pending":
        raise ApiFailure(409, "DOCUMENT_STATE_CONFLICT", "Нельзя активировать эту связь")
    return intent.model_copy(
        update={
            "state": "active",
            "size": receipt.size,
            "sha256": receipt.sha256,
            "file_visibility": receipt.visibility,
            "name": receipt.name,
        }
    )


def approval_role(actor: Actor, mode: ApprovalMode) -> ApprovalRole:
    actor.require("orders.documents.approve")
    if actor.internal and actor.full_view and mode in ("employee", "both"):
        return "employee"
    if actor.kind == "client" and mode in ("client", "both"):
        return "client"
    raise forbidden()


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    link_id: UUID
    version_id: UUID
    actor_id: UUID
    role: ApprovalRole
    revision: Annotated[StrictInt, Field(ge=1)]
    decision: Decision


def approval_satisfied(
    mode: ApprovalMode, link_id: UUID, version_id: UUID, decisions: Iterable[ApprovalDecision]
) -> bool:
    if mode == "none":
        return True
    latest: dict[ApprovalRole, ApprovalDecision] = {}
    for decision in decisions:
        if decision.link_id != link_id or decision.version_id != version_id:
            continue
        if decision.role not in latest or decision.revision > latest[decision.role].revision:
            latest[decision.role] = decision
    roles: tuple[ApprovalRole, ...] = ("employee", "client") if mode == "both" else (mode,)
    return all(role in latest and latest[role].decision == "approved" for role in roles)


def require_active(intent: DocumentIntent) -> None:
    if intent.state != "active":
        raise invalid("Связь с версией пока не подтверждена")
