"""Contract-independent order rules. Only trusted D principals enter the service."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from da_core.errors import ApiFailure, forbidden

Kind = Literal["administrator", "employee", "client", "partner"]
PartyKind = Literal["employee", "client", "partner"]
Visibility = Literal["internal", "client", "partner"]
FieldKind = Literal["text", "integer", "decimal", "boolean", "date", "select"]
Scalar = str | int | bool | None
Title = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256, pattern=r"\S")]
Description = Annotated[str, StringConstraints(strict=True, max_length=10000)]
Source = Annotated[str, StringConstraints(strict=True, max_length=128)]


def invalid(message: str) -> ApiFailure:
    return ApiFailure(422, "VALIDATION_ERROR", message)


@dataclass(frozen=True)
class Actor:
    """A principal verified by D, never built from request body or claimed IDs."""

    id: UUID
    kind: Kind
    permissions: frozenset[str]

    @property
    def internal(self) -> bool:
        return self.kind in ("administrator", "employee")

    @property
    def full_view(self) -> bool:
        return self.internal and "orders.internal.read" in self.permissions

    def require(self, permission: str, *, internal: bool = False) -> None:
        if permission not in self.permissions or (internal and not self.internal):
            raise forbidden()


@dataclass(frozen=True)
class VerifiedParty:
    """Identity and kind checked at a trusted integration boundary; no self-claim."""

    user_id: UUID
    kind: PartyKind


def checked_parties(actor: Actor, parties: Sequence[VerifiedParty]) -> tuple[VerifiedParty, ...]:
    if parties:
        actor.require("orders.participants.manage", internal=True)
    if len({(party.user_id, party.kind) for party in parties}) != len(parties):
        raise invalid("Участник указан повторно")
    if len({party.user_id for party in parties}) != len(parties):
        raise invalid("Участник имеет противоречивые типы")
    if sum(party.kind == "client" for party in parties) > 1:
        raise invalid("Допускается один основной клиент")
    return tuple(parties)


class NumberPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prefix: Annotated[str, StringConstraints(strict=True, max_length=64)] = "DA"
    separator: Annotated[str, StringConstraints(strict=True, max_length=8)] = "-"
    year: StrictBool = True
    month: StrictBool = False
    width: Annotated[StrictInt, Field(ge=1, le=18)] = 6
    reset: Literal["never", "year", "month"] = "year"

    @model_validator(mode="after")
    def consistent(self) -> "NumberPolicy":
        if self.reset == "year" and not self.year:
            raise ValueError("Годовой сброс требует года в номере")
        if self.reset == "month" and not (self.year and self.month):
            raise ValueError("Месячный сброс требует года и месяца в номере")
        if any(ord(c) < 32 or ord(c) == 127 for c in self.prefix + self.separator):
            raise ValueError("Недопустимый символ формата номера")
        return self

    def period(self, on: date) -> str:
        match self.reset:
            case "never":
                return "global"
            case "year":
                return f"year:{on.year:04d}"
            case "month":
                return f"month:{on.year:04d}-{on.month:02d}"

    def format(self, on: date, counter: int) -> str:
        if counter <= 0 or counter > 2**63 - 1:
            raise ApiFailure(409, "NUMBER_RANGE_EXHAUSTED", "Диапазон номеров исчерпан")
        parts = [self.prefix] if self.prefix else []
        if self.year:
            parts.append(f"{on.year:04d}")
        if self.month:
            parts.append(f"{on.month:02d}")
        parts.append(str(counter).zfill(self.width))
        result = self.separator.join(parts)
        if len(result) > 128:
            raise invalid("Номер превышает допустимую длину")
        return result


def default_visibility() -> set[Visibility]:
    return {"internal"}


class FieldDefinition(BaseModel):
    """Snapshot of a template definition or an individual order characteristic."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID = Field(default_factory=uuid4)
    name: Annotated[
        str, StringConstraints(strict=True, min_length=1, max_length=128, pattern=r"\S")
    ]
    kind: FieldKind
    required: StrictBool = False
    visible_to: set[Visibility] = Field(default_factory=default_visibility)
    choices: list[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256)]] = (
        Field(default_factory=list)
    )
    template_definition_id: UUID | None = None

    @model_validator(mode="after")
    def check_choices(self) -> "FieldDefinition":
        if not self.visible_to:
            raise ValueError("Не задана ни одна область видимости")
        if self.kind == "select":
            if not self.choices or len(set(self.choices)) != len(self.choices):
                raise ValueError("Варианты выбора должны быть непустыми и уникальными")
        elif self.choices:
            raise ValueError("Варианты выбора допустимы только для поля списка")
        return self


def validate_values(
    definitions: Sequence[FieldDefinition],
    values: Mapping[UUID, object],
    *,
    require_required: bool,
) -> dict[UUID, Scalar]:
    declared = {definition.id: definition for definition in definitions}
    if len(declared) != len(definitions):
        raise invalid("Повтор определений полей")
    if set(values) - declared.keys():
        raise invalid("Неизвестная характеристика заказа")
    result: dict[UUID, Scalar] = {}
    for key, definition in declared.items():
        value = values.get(key)
        if value is None:
            if definition.required and require_required:
                raise invalid(f"Не заполнено обязательное поле: {definition.name}")
            continue
        valid = False
        match definition.kind:
            case "text":
                valid = isinstance(value, str) and len(value) <= 10000
                if valid and definition.required and require_required and isinstance(value, str):
                    valid = bool(value.strip())
            case "integer":
                valid = type(value) is int and -(2**63) <= value <= 2**63 - 1
            case "decimal":
                # Exact decimal over JSON (not a binary floating-point value).
                valid = (
                    isinstance(value, str)
                    and len(value) <= 128
                    and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value) is not None
                )
            case "boolean":
                valid = type(value) is bool
            case "date":
                if isinstance(value, str):
                    try:
                        valid = date.fromisoformat(value).isoformat() == value
                    except ValueError:
                        pass
            case "select":
                valid = isinstance(value, str) and value in definition.choices
        if not valid or not isinstance(value, (str, int, bool)):
            raise invalid(f"Некорректное значение поля: {definition.name}")
        result[key] = value
    return result


def field_visible(actor: Actor, definition: FieldDefinition) -> bool:
    if actor.internal:
        return actor.full_view and "internal" in definition.visible_to
    return actor.kind in definition.visible_to


def merge_visible_definitions(
    actor: Actor,
    previous: Sequence[FieldDefinition],
    incoming: Sequence[FieldDefinition] | None,
    values: Mapping[UUID, object] | None,
    explicit_ids: frozenset[UUID],
) -> list[FieldDefinition]:
    """A PATCH may replace visible fields only; hidden definitions retain their slots."""
    visible_ids = {d.id for d in previous if field_visible(actor, d)}
    hidden_ids = {d.id for d in previous} - visible_ids
    if explicit_ids - visible_ids or hidden_ids & set(values or {}):
        raise invalid("Неизвестное или недоступное поле заказа")
    if incoming is None:
        return list(previous)
    if hidden_ids & {d.id for d in incoming}:
        raise invalid("Неизвестное или недоступное поле заказа")
    remaining = iter(incoming)
    selected: list[FieldDefinition] = []
    for definition in previous:
        if definition.id in hidden_ids:
            selected.append(definition)
        else:
            replacement = next(remaining, None)
            if replacement is not None:
                selected.append(replacement)
    selected.extend(remaining)
    return selected


def visible_field_values(
    actor: Actor, definitions: Sequence[FieldDefinition], values: Mapping[UUID, Scalar]
) -> list[dict[str, Any]]:
    result = []
    for definition in definitions:
        if not field_visible(actor, definition):
            continue
        data = api_field_definition(definition, external=not actor.internal)
        result.append({"definition": data, "value": values.get(definition.id)})
    return result


def api_field_definition(definition: FieldDefinition, *, external: bool = False) -> dict[str, Any]:
    data = definition.model_dump(mode="json")
    if external:
        return {key: data[key] for key in ("id", "name", "kind", "required", "choices")}
    data["visibleTo"] = sorted(data.pop("visible_to"))
    data["templateDefinitionId"] = data.pop("template_definition_id")
    return data


def strict_deadline_input(value: object, *, calendar: bool) -> object:
    if value is None:
        return None
    if calendar:
        if type(value) is date:
            return value
        if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return value
    else:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        ):
            return value
    raise ValueError("Ожидается дата или момент времени ISO 8601")


def validate_deadline(instant: datetime | None, calendar: date | None) -> None:
    if instant is not None and calendar is not None:
        raise invalid("Укажите либо календарный срок, либо точное время")


class OrderDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    description: Description = ""
    source: Source = ""
    deadline_at: AwareDatetime | None = None
    deadline_date: date | None = None

    @field_validator("deadline_at", mode="before")
    @classmethod
    def strict_instant(cls, value: object) -> object:
        return strict_deadline_input(value, calendar=False)

    @field_validator("deadline_date", mode="before")
    @classmethod
    def strict_calendar(cls, value: object) -> object:
        return strict_deadline_input(value, calendar=True)

    @field_validator("deadline_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def mutually_exclusive(self) -> "OrderDraft":
        if self.deadline_at is not None and self.deadline_date is not None:
            raise ValueError("Укажите только один тип срока")
        return self


class OrderPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None
    description: Description | None = None
    source: Source | None = None
    deadline_at: AwareDatetime | None = None
    deadline_date: date | None = None

    @field_validator("deadline_at", mode="before")
    @classmethod
    def strict_instant(cls, value: object) -> object:
        return strict_deadline_input(value, calendar=False)

    @field_validator("deadline_date", mode="before")
    @classmethod
    def strict_calendar(cls, value: object) -> object:
        return strict_deadline_input(value, calendar=True)

    @field_validator("deadline_at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def no_null_nonnullable(self) -> "OrderPatch":
        for name in ("title", "description", "source"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} не может быть null")
        return self


CopyField = Literal["title", "description", "source", "deadline", "characteristics", "participants"]


class CopySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: set[CopyField]
    title: Title | None = None

    @model_validator(mode="after")
    def title_required(self) -> "CopySelection":
        if self.title is None and "title" not in self.fields:
            raise ValueError("Укажите новое название или выберите копирование названия")
        return self


class OrderSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: Annotated[str, StringConstraints(strict=True, max_length=256)] | None = None
    assignee_id: UUID | None = None
    client_id: UUID | None = None
    partner_id: UUID | None = None
    participant_id: UUID | None = None
    stage_id: UUID | None = None
    archived: StrictBool | None = False
    sort_by: Literal["createdAt", "updatedAt", "deadline", "number"] = "number"
    sort_order: Literal["asc", "desc"] = "asc"
    page: Annotated[StrictInt, Field(ge=1, le=2**63 - 1)] = 1
    page_size: Annotated[StrictInt, Field(ge=1, le=100)] = 20

    @model_validator(mode="after")
    def offset_valid(self) -> "OrderSearch":
        if (self.page - 1) * self.page_size > 2**63 - 1:
            raise ValueError("Слишком большой номер страницы")
        return self

    def authorize_filters(self, actor: Actor) -> None:
        actor.require("orders.read")
        if not actor.full_view and (
            self.sort_by in ("createdAt", "updatedAt")
            or any(
                (
                    self.assignee_id,
                    self.client_id,
                    self.partner_id,
                    self.participant_id,
                    self.stage_id,
                )
            )
        ):
            raise forbidden()


def filter_value(d: FieldDefinition) -> dict[str, Any]:
    value = d.model_dump(mode="json")
    value["visible_to"] = sorted(d.visible_to)
    return value


def canonical_fields(definitions: Sequence[FieldDefinition] | None) -> list[dict[str, Any]] | None:
    return None if definitions is None else [filter_value(d) for d in definitions]
