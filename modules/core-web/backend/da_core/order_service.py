"""Transactional M2 order service; HTTP routes await the agreed contract and D."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import (
    DateTime,
    Numeric,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.elements import ColumnElement

from da_core.errors import ApiFailure, etag_check, forbidden, not_found
from da_core.idempotency import Reservation, reserve
from da_core.inquiry_models import inquiries
from da_core.material_models import document_links, order_comments
from da_core.models import idempotency, outbox
from da_core.notification_events import enqueue
from da_core.order_models import (
    number_policy,
    number_policy_history,
    number_registry,
    number_sequences,
    order_fields,
    order_history,
    orders,
    participants,
)
from da_core.orders_domain import (
    Actor,
    CopySelection,
    FieldDefinition,
    NumberPolicy,
    OrderDraft,
    OrderPatch,
    OrderSearch,
    PartyKind,
    Scalar,
    VerifiedParty,
    canonical_fields,
    checked_parties,
    field_visible,
    filter_value,
    invalid,
    merge_visible_definitions,
    validate_deadline,
    validate_values,
    visible_field_values,
)
from da_core.partner_access import task_clause
from da_core.partner_models import partner_tasks
from da_core.production_models import order_relations, order_stages

PartyClaims = Sequence[tuple[UUID, PartyKind]]
PartyVerifier = Callable[[PartyClaims], Awaitable[Sequence[VerifiedParty]]]


def claims_as_parties(claims: PartyClaims) -> tuple[VerifiedParty, ...]:
    # Only for deterministic payload hashing before verification, never persistence.
    return tuple(VerifiedParty(uid, kind) for uid, kind in claims)


async def resolve_parties(
    actor: Actor,
    claims: PartyClaims | None,
    verified: Sequence[VerifiedParty],
    verifier: PartyVerifier | None,
) -> tuple[VerifiedParty, ...]:
    if claims is None:
        return checked_parties(actor, verified)
    if verified or (claims and verifier is None):
        raise ApiFailure(503, "AUTH_UNAVAILABLE", "Не подтверждены участники")
    parties = await verifier(claims) if claims and verifier is not None else ()
    if set((p.user_id, p.kind) for p in parties) != set(claims):
        raise ApiFailure(503, "AUTH_UNAVAILABLE", "Не подтверждены участники")
    return checked_parties(actor, parties)


class Party(BaseModel):
    user_id: UUID
    kind: PartyKind


class OrderSnapshot(BaseModel):
    id: UUID
    number: str
    title: str
    description: str
    source: str
    state: str
    workflow_id: UUID | None = None
    workflow_version_id: UUID | None = None
    blocked_at: datetime | None = None
    current_stage_id: UUID | None = None
    created_by: UUID
    deadline_at: datetime | None
    deadline_date: date | None
    archived_at: datetime | None
    deleted_at: datetime | None
    revision: int
    created_at: datetime
    updated_at: datetime
    parties: list[Party]
    definitions: list[FieldDefinition]
    values: dict[UUID, Scalar]

    @property
    def tag(self) -> str:
        return f'"{self.id}:{self.revision}"'


@dataclass(frozen=True)
class OrderResult:
    data: dict[str, Any]
    etag: str


def scope(actor: Actor) -> ColumnElement[bool]:
    """Apply business membership, never global admin bypass."""
    kind = "employee" if actor.internal else actor.kind
    member = exists(
        select(participants.c.order_id).where(
            participants.c.order_id == orders.c.id,
            participants.c.user_id == actor.id,
            participants.c.kind == kind,
        )
    )
    if actor.kind == "partner":
        return member & task_clause(orders.c.id, actor.id)
    return or_(orders.c.created_by == actor.id, member) if actor.internal else member


def canonical_parties(parties: Sequence[VerifiedParty] | None) -> list[dict[str, str]] | None:
    if parties is None:
        return None
    return [
        {"user_id": str(p.user_id), "kind": p.kind}
        for p in sorted(parties, key=lambda p: (p.kind, str(p.user_id)))
    ]


def canonical_values(values: Mapping[UUID, object] | None) -> dict[str, object] | None:
    return None if values is None else {str(k): v for k, v in values.items()}


def membership_projection(snapshot: OrderSnapshot) -> OrderResult:
    return OrderResult(
        {"participants": [{"userId": str(p.user_id), "kind": p.kind} for p in snapshot.parties]},
        snapshot.tag,
    )


def project(actor: Actor, snapshot: OrderSnapshot, timezone: ZoneInfo | None = None) -> OrderResult:
    # External and limited internal callers get only explicitly visible data.
    deadline = (
        snapshot.deadline_at.isoformat().replace("+00:00", "Z") if snapshot.deadline_at else None
    )
    today = datetime.now(UTC)
    overdue = (
        today > snapshot.deadline_at
        if snapshot.deadline_at is not None
        else snapshot.deadline_date is not None
        and today.astimezone(timezone or ZoneInfo("Europe/Moscow")).date() > snapshot.deadline_date
    ) and snapshot.state not in ("completed", "delivered", "cancelled")
    public_status = {
        "draft": "Черновик",
        "active": "В работе",
        "paused": "Приостановлен",
        "completed": "Готов",
        "delivered": "Выдан",
        "cancelled": "Отменён",
    }[snapshot.state]
    data: dict[str, Any] = {
        "id": str(snapshot.id),
        "number": snapshot.number,
        "title": snapshot.title,
        "deadline": deadline,
        "deadlineDate": (snapshot.deadline_date.isoformat() if snapshot.deadline_date else None),
        "externalStatus": public_status,
        "characteristics": visible_field_values(actor, snapshot.definitions, snapshot.values),
    }
    if actor.full_view:
        data.update(
            {
                "description": snapshot.description,
                "source": snapshot.source,
                "state": snapshot.state,
                "archived": snapshot.archived_at is not None,
                "clientId": next(
                    (str(p.user_id) for p in snapshot.parties if p.kind == "client"), None
                ),
                "partnerIds": [str(p.user_id) for p in snapshot.parties if p.kind == "partner"],
                "assigneeIds": [str(p.user_id) for p in snapshot.parties if p.kind == "employee"],
                "workflowId": str(snapshot.workflow_id) if snapshot.workflow_id else None,
                "workflowVersionId": str(snapshot.workflow_version_id)
                if snapshot.workflow_version_id
                else None,
                "currentStageId": str(snapshot.current_stage_id)
                if snapshot.current_stage_id
                else None,
                "blocked": snapshot.blocked_at is not None,
                "overdue": overdue,
                "createdAt": snapshot.created_at.isoformat().replace("+00:00", "Z"),
                "updatedAt": snapshot.updated_at.isoformat().replace("+00:00", "Z"),
            }
        )
    return OrderResult(data, snapshot.tag)


async def load_snapshots(
    conn: AsyncConnection,
    rows: Sequence[RowMapping],
) -> list[OrderSnapshot]:
    """Load pages in three total queries instead of per-order queries."""
    if not rows:
        return []
    ids = [row["id"] for row in rows]
    memberships: dict[UUID, list[Party]] = defaultdict(list)
    definitions: dict[UUID, list[FieldDefinition]] = defaultdict(list)
    values: dict[UUID, dict[UUID, Scalar]] = defaultdict(dict)
    for row in (
        await conn.execute(
            select(participants)
            .where(participants.c.order_id.in_(ids))
            .order_by(participants.c.kind, participants.c.user_id)
        )
    ).mappings():
        memberships[row["order_id"]].append(Party(user_id=row["user_id"], kind=row["kind"]))
    for row in (
        await conn.execute(
            select(order_fields)
            .where(order_fields.c.order_id.in_(ids))
            .order_by(order_fields.c.position, order_fields.c.id)
        )
    ).mappings():
        definitions[row["order_id"]].append(FieldDefinition.model_validate(row["definition"]))
        if row["value"] is not None:
            values[row["order_id"]][row["id"]] = row["value"]
    active_stages: dict[UUID, list[UUID]] = defaultdict(list)
    for row in (
        await conn.execute(
            select(order_stages.c.order_id, order_stages.c.id).where(
                order_stages.c.order_id.in_(ids),
                order_stages.c.retired_at.is_(None),
                order_stages.c.state == "in_progress",
            )
        )
    ).mappings():
        active_stages[row["order_id"]].append(row["id"])
    return [
        OrderSnapshot.model_validate(
            {
                **row,
                "current_stage_id": active_stages[row["id"]][0]
                if len(active_stages[row["id"]]) == 1
                else None,
                "parties": memberships[row["id"]],
                "definitions": definitions[row["id"]],
                "values": values[row["id"]],
            }
        )
        for row in rows
    ]


async def find(
    conn: AsyncConnection,
    actor: Actor,
    order_id: UUID,
    *,
    lock: bool = False,
    include_deleted: bool = False,
) -> RowMapping:
    query = select(orders).where(orders.c.id == order_id, scope(actor))
    if not include_deleted:
        query = query.where(orders.c.deleted_at.is_(None))
    if lock:
        query = query.with_for_update()
    row = (await conn.execute(query)).mappings().one_or_none()
    if row is None:
        raise not_found()
    if lock:
        # Membership may have been replaced while this request waited for the order lock.
        # Read it again after acquisition, in a fresh READ COMMITTED statement.
        checked = await conn.scalar(
            select(orders.c.id).where(orders.c.id == order_id, scope(actor))
        )
        if checked is None:
            raise not_found()
    return row


async def project_replay(
    conn: AsyncConnection, actor: Actor, previous: OrderSnapshot, timezone: ZoneInfo
) -> OrderResult:
    # Preserve the original outcome and revision, but never replay fields whose
    # access was changed or removed after the write. Serialize with field edits.
    await find(conn, actor, previous.id, lock=True)
    visible_ids = {
        row.id
        for row in (
            await conn.execute(
                select(order_fields.c.id, order_fields.c.definition).where(
                    order_fields.c.order_id == previous.id
                )
            )
        )
        if field_visible(actor, FieldDefinition.model_validate(row.definition))
    }
    safe = previous.model_copy(
        update={"definitions": [d for d in previous.definitions if d.id in visible_ids]}
    )
    return project(actor, safe, timezone)


async def remember(
    conn: AsyncConnection,
    actor: Actor,
    mutation: Reservation[OrderSnapshot],
    result: OrderSnapshot,
    previous: OrderSnapshot | None,
    action: str,
    now: datetime,
    correlation_id: UUID,
    *,
    history_details: dict[str, Any] | None = None,
) -> None:
    snapshot = result.model_dump(mode="json")
    await conn.execute(
        insert(order_history).values(
            id=uuid4(),
            order_id=result.id,
            actor_id=actor.id,
            action=action,
            occurred_at=now,
            correlation_id=correlation_id,
            before=(previous.model_dump(mode="json") if previous else None),
            after={**snapshot, **(history_details or {})},
        )
    )
    await conn.execute(
        insert(outbox).values(
            event_id=uuid4(),
            actor_id=actor.id,
            object_type="order",
            object_id=result.id,
            action=action,
            result="success",
            occurred_at=now,
            correlation_id=correlation_id,
        )
    )
    # Same transaction as order, history, and idempotency. Only current
    # authorized recipients are captured, and removed parties cannot read.
    if action in ("order.create", "order.copy", "order.update", "order.participants.replace"):
        employees = {p.user_id for p in result.parties if p.kind == "employee"}
        former = (
            {p.user_id for p in previous.parties if p.kind == "employee"} if previous else set()
        )
        if employees != former:
            await enqueue(
                conn,
                order_id=result.id,
                object_id=result.id,
                actor_id=actor.id,
                kind="order.assignment.update",
                audience="internal",
                partner_id=None,
                occurred_at=now,
                correlation_id=correlation_id,
            )
        if previous is not None and (result.deadline_at, result.deadline_date) != (
            previous.deadline_at,
            previous.deadline_date,
        ):
            for audience in ("internal", "client"):
                await enqueue(
                    conn,
                    order_id=result.id,
                    object_id=result.id,
                    actor_id=actor.id,
                    kind="order.deadline.update",
                    audience=audience,
                    partner_id=None,
                    occurred_at=now,
                    correlation_id=correlation_id,
                )
    await conn.execute(
        insert(idempotency).values(
            actor_id=actor.id,
            operation=mutation.operation,
            key_hash=mutation.key_digest,
            request_hash=mutation.payload_digest,
            order_id=result.id,
            object_id=None,
            response=snapshot,
            etag=result.tag,
        )
    )


async def allocate_number(
    conn: AsyncConnection,
    order_id: UUID,
    on: date,
) -> str:
    row = (
        await conn.execute(
            select(number_policy.c.policy)
            .where(number_policy.c.singleton == 1)
            .with_for_update(read=True)
        )
    ).one()
    policy = NumberPolicy.model_validate(row[0])
    period = policy.period(on)
    # The unique period row serializes allocation without MAX+1.
    statement = pg_insert(number_sequences).values(period=period, counter=1)
    increment = statement.on_conflict_do_update(
        index_elements=[number_sequences.c.period],
        set_={"counter": number_sequences.c.counter + 1},
        where=number_sequences.c.counter < 2**63 - 1,
    ).returning(number_sequences.c.counter)
    for _ in range(10):
        counter = (await conn.execute(increment)).scalar_one_or_none()
        if counter is None:
            raise ApiFailure(409, "NUMBER_RANGE_EXHAUSTED", "Диапазон номеров исчерпан")
        candidate = policy.format(on, counter)
        # Reused formatting/reset settings cannot recycle a previous number.
        allocated = await conn.scalar(
            pg_insert(number_registry)
            .values(
                number=candidate,
                order_id=order_id,
            )
            .on_conflict_do_nothing(index_elements=[number_registry.c.number])
            .returning(number_registry.c.number)
        )
        if allocated is not None:
            return str(allocated)
        # When a format/reset changes, a new period's first numbers may all
        # exist. The period row is already locked by UPSERT. Advance the counter
        # beyond previously allocated numeric suffixes for this rendered prefix;
        # the registry's UNIQUE constraint is still the authoritative guard.
        prefix = candidate[: -len(str(counter).zfill(policy.width))]
        suffix = func.substr(number_registry.c.number, len(prefix) + 1)
        numeric_suffix = case(
            (suffix.op("~")(r"^[0-9]{1,19}$"), cast(suffix, Numeric(19, 0))),
            else_=None,
        )
        previous_high = await conn.scalar(
            select(func.max(numeric_suffix)).where(
                func.left(number_registry.c.number, len(prefix)) == prefix,
                numeric_suffix <= 2**63 - 1,
            )
        )
        high = max(counter, int(previous_high or 0))
        if high >= 2**63 - 1:
            raise ApiFailure(409, "NUMBER_RANGE_EXHAUSTED", "Диапазон номеров исчерпан")
        await conn.execute(
            update(number_sequences)
            .where(
                number_sequences.c.period == period,
            )
            .values(counter=high)
        )
    raise ApiFailure(409, "NUMBER_RANGE_EXHAUSTED", "Не найден свободный номер")


async def write_parties(
    conn: AsyncConnection,
    order_id: UUID,
    parties: Sequence[VerifiedParty],
) -> None:
    await conn.execute(delete(participants).where(participants.c.order_id == order_id))
    if parties:
        await conn.execute(
            insert(participants),
            [{"order_id": order_id, "user_id": p.user_id, "kind": p.kind} for p in parties],
        )


async def write_fields(
    conn: AsyncConnection,
    order_id: UUID,
    definitions: Sequence[FieldDefinition],
    values: Mapping[UUID, Scalar],
) -> None:
    await conn.execute(delete(order_fields).where(order_fields.c.order_id == order_id))
    if definitions:
        await conn.execute(
            insert(order_fields),
            [
                {
                    "order_id": order_id,
                    "id": d.id,
                    "position": i,
                    "definition": filter_value(d),
                    "value": values.get(d.id),
                }
                for i, d in enumerate(definitions)
            ],
        )


def history_details(before: Any, after: Any) -> dict[str, Any]:
    """Only business metadata; never expose raw field snapshots to history clients."""
    result: dict[str, Any] = {}
    if not isinstance(after, dict):
        return result
    for field in ("reason", "stageId", "relatedOrderId"):
        if after.get(field) is not None:
            result[field] = after[field]
    keys = {
        "state": "state",
        "deadline_at": "deadline",
        "deadline_date": "deadlineDate",
        "blocked_at": "blockedAt",
        "assignee_id": "assigneeId",
        "accepted": "accepted",
    }

    def changed(source: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
        return {
            name: {"before": source.get(key), "after": target.get(key)}
            for key, name in keys.items()
            if key in source and key in target and source[key] != target[key]
        }

    if isinstance(before, dict):
        fields = changed(before, after)
        if fields:
            result["changes"] = fields
    stage_before = before if isinstance(before, list) else after.get("previousStages", [])
    stage_after = after.get("after", after.get("newStages", after.get("stages", [])))
    if isinstance(stage_before, list) and isinstance(stage_after, list):
        previous = {s["id"]: s for s in stage_before if isinstance(s, dict) and "id" in s}
        changes = []
        for stage in stage_after:
            if not isinstance(stage, dict) or "id" not in stage:
                continue
            fields = changed(previous.get(stage["id"], {}), stage)
            if fields:
                changes.append(
                    {"stageId": stage["id"], "stageName": stage["name"], "changes": fields}
                )
        if changes:
            result["stageChanges"] = changes
    return result


class OrderService:
    def __init__(
        self,
        engine: AsyncEngine,
        organization_timezone: ZoneInfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.engine = engine
        self.timezone = organization_timezone
        self.clock = clock

    async def read_number_policy(self, actor: Actor) -> tuple[NumberPolicy, int]:
        actor.require("orders.numbering.manage", internal=True)
        async with self.engine.connect() as conn:
            row = (
                (await conn.execute(select(number_policy).where(number_policy.c.singleton == 1)))
                .mappings()
                .one()
            )
        return NumberPolicy.model_validate(row["policy"]), int(row["revision"])

    async def configure_numbering(
        self,
        actor: Actor,
        policy: NumberPolicy,
        expected_revision: int,
        correlation_id: UUID,
        *,
        key: str,
    ) -> int:
        actor.require("orders.numbering.manage", internal=True)
        if not 16 <= len(key) <= 128 or not key.strip():
            raise invalid("Некорректный ключ операции")
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        new = policy.model_dump(mode="json")
        request_hash = hashlib.sha256(
            json.dumps(
                {"policy": new, "revision": expected_revision},
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        lock_key = int.from_bytes(
            hashlib.sha256(f"{actor.id}:order-numbering:{key_hash}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        async with self.engine.begin() as conn:
            if not await conn.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_key}
            ):
                raise ApiFailure(409, "REQUEST_IN_PROGRESS", "Запрос ещё выполняется")
            previous = (
                (
                    await conn.execute(
                        select(number_policy_history).where(
                            number_policy_history.c.actor_id == actor.id,
                            number_policy_history.c.key_hash == key_hash,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if previous is not None:
                if previous["request_hash"] != request_hash:
                    raise ApiFailure(
                        422, "IDEMPOTENCY_CONFLICT", "Ключ использован для другого запроса"
                    )
                return int(previous["revision"])
            old = (
                (
                    await conn.execute(
                        select(number_policy)
                        .where(number_policy.c.singleton == 1)
                        .with_for_update()
                    )
                )
                .mappings()
                .one()
            )
            if old["revision"] != expected_revision:
                raise ApiFailure(412, "STALE_VERSION", "Настройки нумерации изменены")
            next_revision = expected_revision + 1
            now = self.clock()
            await conn.execute(
                update(number_policy)
                .where(
                    number_policy.c.singleton == 1,
                    number_policy.c.revision == expected_revision,
                )
                .values(policy=new, revision=next_revision)
            )
            await conn.execute(
                insert(number_policy_history).values(
                    revision=next_revision,
                    actor_id=actor.id,
                    occurred_at=now,
                    correlation_id=correlation_id,
                    before=old["policy"],
                    after=new,
                    key_hash=key_hash,
                    request_hash=request_hash,
                )
            )
            await conn.execute(
                insert(outbox).values(
                    event_id=uuid4(),
                    actor_id=actor.id,
                    object_type="system",
                    object_id=uuid5(NAMESPACE_URL, "da:core:order-number-policy"),
                    action="order.numbering.configure",
                    result="success",
                    occurred_at=now,
                    correlation_id=correlation_id,
                )
            )
        return next_revision

    async def _create(
        self,
        conn: AsyncConnection,
        actor: Actor,
        draft: OrderDraft,
        definitions: Sequence[FieldDefinition],
        values: Mapping[UUID, Scalar],
        parties: Sequence[VerifiedParty],
        now: datetime,
    ) -> OrderSnapshot:
        order_id = uuid4()
        number = await allocate_number(conn, order_id, now.astimezone(self.timezone).date())
        row = (
            (
                await conn.execute(
                    insert(orders)
                    .values(
                        id=order_id,
                        number=number,
                        created_by=actor.id,
                        **draft.model_dump(),
                        created_at=now,
                        updated_at=now,
                    )
                    .returning(*orders.c)
                )
            )
            .mappings()
            .one()
        )
        await write_parties(conn, order_id, parties)
        await write_fields(conn, order_id, definitions, values)
        return (await load_snapshots(conn, [row]))[0]

    async def create(
        self,
        actor: Actor,
        key: str,
        draft: OrderDraft,
        correlation_id: UUID,
        *,
        definitions: Sequence[FieldDefinition] = (),
        values: Mapping[UUID, object] | None = None,
        verified_parties: Sequence[VerifiedParty] = (),
        claimed_parties: PartyClaims | None = None,
        verifier: PartyVerifier | None = None,
        confirm_required: bool = False,
    ) -> OrderResult:
        actor.require("orders.write", internal=True)
        if definitions and not actor.full_view:
            raise forbidden()
        parties = checked_parties(
            actor,
            claims_as_parties(claimed_parties) if claimed_parties is not None else verified_parties,
        )
        checked = validate_values(definitions, values or {}, require_required=confirm_required)
        payload = {
            "draft": draft.model_dump(mode="json"),
            "definitions": canonical_fields(definitions),
            "values": canonical_values(checked),
            "parties": canonical_parties(parties),
            "confirm_required": confirm_required,
        }
        async with self.engine.begin() as conn:
            mutation = await reserve(
                conn, actor, "POST /api/v1/orders", key, payload, OrderSnapshot
            )
            if mutation.prior is not None:
                return await project_replay(conn, actor, mutation.prior, self.timezone)
            parties = await resolve_parties(actor, claimed_parties, verified_parties, verifier)
            now = self.clock()
            result = await self._create(conn, actor, draft, definitions, checked, parties, now)
            await remember(conn, actor, mutation, result, None, "order.create", now, correlation_id)
        return project(actor, result, self.timezone)

    async def membership_for_trusted_service(
        self,
        order_id: UUID,
        user_id: UUID,
    ) -> dict[str, Any]:
        # Only D adapter may call this, after its dedicated service identity
        # has been verified. No recursive call to D.
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                row = (
                    (
                        await conn.execute(
                            select(orders).where(
                                orders.c.id == order_id, orders.c.deleted_at.is_(None)
                            )
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    raise not_found()
                kinds = set(
                    (
                        await conn.execute(
                            select(participants.c.kind).where(
                                participants.c.order_id == order_id,
                                participants.c.user_id == user_id,
                            )
                        )
                    ).scalars()
                )
                if "partner" in kinds and not await conn.scalar(
                    select(task_clause(order_id, user_id))
                ):
                    kinds.discard("partner")
                if row["created_by"] == user_id:
                    kinds.add("employee")
        return {
            "orderId": str(order_id),
            "userId": str(user_id),
            "kinds": sorted(kinds),
            "archived": row["archived_at"] is not None,
        }

    async def get(self, actor: Actor, order_id: UUID) -> OrderResult:
        actor.require("orders.read")
        if actor.kind == "partner":
            raise not_found()  # External partner has a task workspace, not a whole order card.
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                row = await find(conn, actor, order_id)
                snapshot = (await load_snapshots(conn, [row]))[0]
        return project(actor, snapshot, self.timezone)

    async def list(self, actor: Actor, query: OrderSearch) -> dict[str, Any]:
        query.authorize_filters(actor)
        if actor.kind == "partner":
            raise forbidden()
        conditions = [orders.c.deleted_at.is_(None), scope(actor)]
        if query.stage_id is not None:
            conditions.append(
                exists(
                    select(order_stages.c.id).where(
                        order_stages.c.order_id == orders.c.id,
                        order_stages.c.retired_at.is_(None),
                        or_(
                            order_stages.c.id == query.stage_id,
                            order_stages.c.template_stage_id == query.stage_id,
                        ),
                    )
                )
            )
        if query.archived is not None:
            conditions.append(
                orders.c.archived_at.is_not(None)
                if query.archived
                else orders.c.archived_at.is_(None)
            )
        if query.q:
            q = query.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            columns = [orders.c.number, orders.c.title]
            if actor.full_view:
                columns.extend([orders.c.source, orders.c.description])
            conditions.append(or_(*[column.ilike(f"%{q}%", escape="\\") for column in columns]))
        for target, kind in (
            (query.assignee_id, "employee"),
            (query.client_id, "client"),
            (query.partner_id, "partner"),
            (query.participant_id, None),
        ):
            if target is not None:
                participant_query = select(participants.c.order_id).where(
                    participants.c.order_id == orders.c.id,
                    participants.c.user_id == target,
                )
                if kind is not None:
                    participant_query = participant_query.where(participants.c.kind == kind)
                conditions.append(exists(participant_query))
        deadline = func.coalesce(
            orders.c.deadline_at,
            func.timezone(self.timezone.key, cast(orders.c.deadline_date, DateTime())),
        )
        sort = {
            "createdAt": orders.c.created_at,
            "updatedAt": orders.c.updated_at,
            "deadline": deadline,
            "number": orders.c.number,
        }[query.sort_by]
        ordering = (
            sort.asc().nulls_last() if query.sort_order == "asc" else sort.desc().nulls_last()
        )
        tiebreaker = orders.c.id.asc() if query.sort_order == "asc" else orders.c.id.desc()
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                count = await conn.scalar(
                    select(func.count()).select_from(orders).where(*conditions)
                )
                rows = (
                    (
                        await conn.execute(
                            select(orders)
                            .where(*conditions)
                            .order_by(
                                ordering,
                                tiebreaker,
                            )
                            .offset((query.page - 1) * query.page_size)
                            .limit(query.page_size)
                        )
                    )
                    .mappings()
                    .all()
                )
                snapshots = await load_snapshots(conn, rows)
        return {
            "data": [project(actor, s, self.timezone).data for s in snapshots],
            "totalItems": count,
            "page": query.page,
            "pageSize": query.page_size,
        }

    async def history(
        self,
        actor: Actor,
        order_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        actor.require("orders.history.read", internal=True)
        if not actor.full_view:
            raise forbidden()
        if page < 1 or not 1 <= page_size <= 100 or (page - 1) * page_size > 2**63 - 1:
            raise invalid("Некорректная страница")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                await find(conn, actor, order_id)
                count = await conn.scalar(
                    select(func.count())
                    .select_from(order_history)
                    .where(order_history.c.order_id == order_id)
                )
                rows = (
                    (
                        await conn.execute(
                            select(
                                order_history.c.id,
                                order_history.c.actor_id,
                                order_history.c.action,
                                order_history.c.occurred_at,
                                order_history.c.correlation_id,
                                order_history.c.after,
                                order_history.c.before,
                            )
                            .where(order_history.c.order_id == order_id)
                            .order_by(
                                order_history.c.occurred_at.desc(),
                                order_history.c.id.desc(),
                            )
                            .offset((page - 1) * page_size)
                            .limit(page_size)
                        )
                    )
                    .mappings()
                    .all()
                )
        return {
            "data": [
                {
                    "id": str(row["id"]),
                    "actorId": str(row["actor_id"]),
                    "action": row["action"],
                    "createdAt": row["occurred_at"].isoformat().replace("+00:00", "Z"),
                    "correlationId": str(row["correlation_id"]),
                    **history_details(row["before"], row["after"]),
                }
                for row in rows
            ],
            "totalItems": count,
            "page": page,
            "pageSize": page_size,
        }

    async def patch(
        self,
        actor: Actor,
        order_id: UUID,
        key: str,
        if_match: str | None,
        patch: OrderPatch,
        correlation_id: UUID,
        *,
        definitions: Sequence[FieldDefinition] | None = None,
        values: Mapping[UUID, object] | None = None,
        verified_parties: Sequence[VerifiedParty] | None = None,
        claimed_parties: PartyClaims | None = None,
        verifier: PartyVerifier | None = None,
        explicit_field_ids: frozenset[UUID] = frozenset(),
        confirm_required: bool = False,
        membership_only: bool = False,
    ) -> OrderResult:
        actor.require(
            "orders.participants.manage" if membership_only else "orders.write", internal=True
        )
        replacing_parties = verified_parties is not None or claimed_parties is not None
        if membership_only and (
            not replacing_parties
            or patch.model_fields_set
            or definitions is not None
            or values is not None
            or confirm_required
        ):
            raise invalid("Операция заменяет только участников")
        if definitions is not None or values is not None or confirm_required:
            if not actor.full_view:
                raise forbidden()
        parties = (
            claims_as_parties(claimed_parties) if claimed_parties is not None else verified_parties
        )
        if replacing_parties:
            actor.require("orders.participants.manage", internal=True)
            checked_parties(actor, parties or ())
        changes = patch.model_dump(exclude_unset=True)
        if not changes and definitions is None and values is None and not replacing_parties:
            if not confirm_required:
                raise invalid("Нет изменений")
        payload = {
            "patch": patch.model_dump(mode="json", exclude_unset=True),
            "if_match": if_match,
            "definitions": canonical_fields(definitions),
            "values": canonical_values(values),
            "parties": canonical_parties(parties),
            "explicit_field_ids": sorted(str(i) for i in explicit_field_ids),
            "confirm_required": confirm_required,
        }
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id)
            operation = (
                f"PUT /api/v1/orders/{order_id}/participants"
                if membership_only
                else f"PATCH /api/v1/orders/{order_id}"
            )
            mutation = await reserve(conn, actor, operation, key, payload, OrderSnapshot)
            row = await find(conn, actor, order_id, lock=True)
            if mutation.prior is not None:
                return (
                    membership_projection(mutation.prior)
                    if membership_only
                    else await project_replay(conn, actor, mutation.prior, self.timezone)
                )
            previous = (await load_snapshots(conn, [row]))[0]
            etag_check(if_match, previous.tag)
            if previous.archived_at is not None or previous.blocked_at is not None:
                raise ApiFailure(
                    409,
                    "ORDER_PROTECTED",
                    "Архивный или заблокированный заказ нельзя редактировать",
                )
            validate_deadline(
                changes.get("deadline_at", previous.deadline_at),
                changes.get("deadline_date", previous.deadline_date),
            )
            if definitions is not None or values is not None or confirm_required:
                selected = merge_visible_definitions(
                    actor, previous.definitions, definitions, values, explicit_field_ids
                )
                locked_definitions = {
                    d.id: d for d in previous.definitions if d.template_definition_id is not None
                }
                if not set(locked_definitions) <= {d.id for d in selected}:
                    raise invalid("Нельзя удалять определения применённого шаблона")
                for i, current in enumerate(selected):
                    original = locked_definitions.get(current.id)
                    if original is not None:
                        if (
                            current.model_copy(
                                update={"template_definition_id": original.template_definition_id}
                            )
                            != original
                        ):
                            raise invalid("Нельзя менять определения применённого шаблона")
                        selected[i] = original
                retained: dict[UUID, object] = {
                    k: v for k, v in previous.values.items() if k in {d.id for d in selected}
                }
                retained.update(values or {})
                hidden = [d for d in previous.definitions if not field_visible(actor, d)]
                if hidden:
                    try:
                        validate_values(
                            hidden,
                            {d.id: retained[d.id] for d in hidden if d.id in retained},
                            require_required=confirm_required or previous.state != "draft",
                        )
                    except ApiFailure:
                        raise invalid("Скрытые характеристики не готовы к подтверждению") from None
                checked = validate_values(
                    selected,
                    retained,
                    require_required=confirm_required or previous.state != "draft",
                )
                await write_fields(conn, order_id, selected, checked)
            if replacing_parties:
                checked_members = await resolve_parties(
                    actor, claimed_parties, verified_parties or (), verifier
                )
                await write_parties(conn, order_id, checked_members)
            now = self.clock()
            updated = (
                (
                    await conn.execute(
                        update(orders)
                        .where(
                            orders.c.id == order_id,
                            orders.c.revision == previous.revision,
                        )
                        .values(**changes, revision=previous.revision + 1, updated_at=now)
                        .returning(*orders.c)
                    )
                )
                .mappings()
                .one()
            )
            result = (await load_snapshots(conn, [updated]))[0]
            await remember(
                conn,
                actor,
                mutation,
                result,
                previous,
                ("order.participants.replace" if membership_only else "order.update"),
                now,
                correlation_id,
            )
        return (
            membership_projection(result)
            if membership_only
            else project(actor, result, self.timezone)
        )

    async def participants(self, actor: Actor, order_id: UUID) -> OrderResult:
        actor.require("orders.participants.manage", internal=True)
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                row = await find(conn, actor, order_id)
                snapshot = (await load_snapshots(conn, [row]))[0]
        return membership_projection(snapshot)

    async def copy(
        self,
        actor: Actor,
        source_id: UUID,
        key: str,
        selection: CopySelection,
        correlation_id: UUID,
        *,
        verified_parties: Sequence[VerifiedParty] = (),
        verifier: PartyVerifier | None = None,
    ) -> OrderResult:
        actor.require("orders.read")
        actor.require("orders.write", internal=True)
        if selection.fields - {"title", "deadline"} and not actor.full_view:
            raise forbidden()
        if "participants" in selection.fields:
            actor.require("orders.participants.manage", internal=True)
        elif verified_parties:
            raise invalid("Копирование участников не выбрано")
        parties = checked_parties(actor, verified_parties)
        payload = {
            "title": selection.title,
            "fields": sorted(selection.fields),
        }
        async with self.engine.begin() as conn:
            await find(conn, actor, source_id)
            mutation = await reserve(
                conn, actor, f"POST /api/v1/orders/{source_id}/copy", key, payload, OrderSnapshot
            )
            row = await find(conn, actor, source_id, lock=True)
            if mutation.prior is not None:
                return await project_replay(conn, actor, mutation.prior, self.timezone)
            source = (await load_snapshots(conn, [row]))[0]
            if "participants" in selection.fields and verifier is not None:
                parties = await resolve_parties(
                    actor, [(p.user_id, p.kind) for p in source.parties], (), verifier
                )
            if "participants" in selection.fields and set(
                (p.user_id, p.kind) for p in source.parties
            ) != set((p.user_id, p.kind) for p in parties):
                raise invalid("Не подтверждены все копируемые участники")
            draft = OrderDraft(
                title=selection.title or source.title,
                description=source.description if "description" in selection.fields else "",
                source=source.source if "source" in selection.fields else "",
                deadline_at=source.deadline_at if "deadline" in selection.fields else None,
                deadline_date=source.deadline_date if "deadline" in selection.fields else None,
            )
            definitions = []
            values: dict[UUID, Scalar] = {}
            if "characteristics" in selection.fields:
                for d in source.definitions:
                    if not field_visible(actor, d):
                        continue
                    new = d.model_copy(update={"id": uuid4()})
                    definitions.append(new)
                    if d.id in source.values:
                        values[new.id] = source.values[d.id]
            now = self.clock()
            result = await self._create(conn, actor, draft, definitions, values, parties, now)
            await remember(conn, actor, mutation, result, None, "order.copy", now, correlation_id)
        return project(actor, result, self.timezone)

    async def lifecycle(
        self,
        actor: Actor,
        order_id: UUID,
        key: str,
        if_match: str | None,
        correlation_id: UUID,
        *,
        remove: bool,
    ) -> OrderResult | None:
        actor.require("orders.delete" if remove else "orders.archive", internal=True)
        operation = (
            f"DELETE /api/v1/orders/{order_id}"
            if remove
            else f"POST /api/v1/orders/{order_id}/archive"
        )
        async with self.engine.begin() as conn:
            await find(conn, actor, order_id, include_deleted=remove)
            mutation = await reserve(
                conn, actor, operation, key, {"if_match": if_match}, OrderSnapshot
            )
            row = await find(conn, actor, order_id, include_deleted=remove, lock=True)
            if mutation.prior is not None:
                return (
                    None
                    if remove
                    else await project_replay(conn, actor, mutation.prior, self.timezone)
                )
            previous = (await load_snapshots(conn, [row]))[0]
            if previous.deleted_at is not None:
                raise not_found()
            etag_check(if_match, previous.tag)
            if remove:
                # M2 owns only draft orders with membership/fields. M3/M5 must
                # extend this guard before enabling stage relations or logical
                # document links. Tombstones never erase physical data.
                has_relation = await conn.scalar(
                    select(
                        exists(
                            select(order_relations.c.source_id).where(
                                or_(
                                    order_relations.c.source_id == order_id,
                                    order_relations.c.target_id == order_id,
                                )
                            )
                        )
                    )
                )
                has_stage = await conn.scalar(
                    select(
                        exists(select(order_stages.c.id).where(order_stages.c.order_id == order_id))
                    )
                )
                has_materials = await conn.scalar(
                    select(
                        exists(
                            select(document_links.c.id).where(
                                document_links.c.order_id == order_id,
                                document_links.c.state != "cancelled",
                            )
                        )
                        | exists(
                            select(order_comments.c.id).where(order_comments.c.order_id == order_id)
                        )
                    )
                )
                if (
                    previous.state != "draft"
                    or previous.parties
                    or previous.workflow_id
                    or has_relation
                    or has_stage
                    or has_materials
                    or bool(
                        await conn.scalar(
                            select(
                                exists(
                                    select(inquiries.c.id).where(
                                        inquiries.c.linked_order_id == order_id
                                    )
                                )
                            )
                        )
                    )
                    or bool(
                        await conn.scalar(
                            select(
                                exists(
                                    select(partner_tasks.c.id).where(
                                        partner_tasks.c.order_id == order_id
                                    )
                                )
                            )
                        )
                    )
                ):
                    raise ApiFailure(409, "ORDER_PROTECTED", "Заказ имеет защищённые связи")
            elif previous.archived_at is not None:
                raise ApiFailure(409, "ORDER_ARCHIVED", "Заказ уже в архиве")
            now = self.clock()
            changes = {"deleted_at" if remove else "archived_at": now}
            row = (
                (
                    await conn.execute(
                        update(orders)
                        .where(
                            orders.c.id == order_id,
                            orders.c.revision == previous.revision,
                        )
                        .values(**changes, revision=previous.revision + 1, updated_at=now)
                        .returning(*orders.c)
                    )
                )
                .mappings()
                .one()
            )
            result = (await load_snapshots(conn, [row]))[0]
            await remember(
                conn,
                actor,
                mutation,
                result,
                previous,
                "order.delete" if remove else "order.archive",
                now,
                correlation_id,
            )
        return None if remove else project(actor, result, self.timezone)
