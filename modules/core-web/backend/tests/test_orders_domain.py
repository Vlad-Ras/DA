from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from da_core.errors import ApiFailure
from da_core.orders_domain import (
    Actor,
    FieldDefinition,
    NumberPolicy,
    OrderDraft,
    OrderPatch,
    validate_values,
    visible_field_values,
)


def test_number_formats_and_period_reset() -> None:
    policy = NumberPolicy(prefix="DA", separator="/", width=4, year=True, month=True, reset="month")
    assert policy.period(date(2026, 12, 31)) == "month:2026-12"
    assert policy.period(date(2027, 1, 1)) == "month:2027-01"
    assert policy.format(date(2026, 12, 31), 12) == "DA/2026/12/0012"
    assert policy.format(date(2026, 12, 31), 12345) == "DA/2026/12/12345"
    with pytest.raises(ValidationError):
        NumberPolicy(year=False, month=True, reset="month")


def test_order_patch_cannot_change_number_state_or_workflow() -> None:
    for key in ("number", "state", "workflowId"):
        with pytest.raises(ValidationError):
            OrderPatch.model_validate({key: "x"})
    with pytest.raises(ValidationError):
        OrderPatch(title=None)
    with pytest.raises(ValidationError):
        OrderDraft(title="  ")


def test_calendar_and_instant_have_distinct_types() -> None:
    draft = OrderDraft(title="Test", deadline_date=date(2026, 12, 25))
    assert draft.deadline_at is None
    with pytest.raises(ValidationError):
        OrderDraft(title="Test", deadline_at=datetime.now(UTC), deadline_date=date.today())
    with pytest.raises(ValidationError):
        OrderDraft(title="Test", deadline_at=datetime(2026, 12, 25))
    assert "deadline_date" in OrderPatch(deadline_date=None).model_fields_set


def test_typed_fields_are_strict_unknown_rejected_and_required_on_confirmation() -> None:
    number = FieldDefinition(name="Тираж", kind="integer", required=True)
    opt = FieldDefinition(name="Материал", kind="select", choices=["бумага", "картон"])
    for value in (True, "123", 1.5, 2**63):
        with pytest.raises(ApiFailure):
            validate_values([number, opt], {number.id: value}, require_required=False)
    assert validate_values([number, opt], {}, require_required=False) == {}
    with pytest.raises(ApiFailure):
        validate_values([number, opt], {}, require_required=True)
    with pytest.raises(ApiFailure):
        validate_values([number, opt], {uuid4(): 1}, require_required=False)
    with pytest.raises(ApiFailure):
        validate_values([number, opt], {number.id: 12, opt.id: "ткань"}, require_required=True)
    assert validate_values(
        [number, opt], {number.id: 12, opt.id: "бумага"}, require_required=True
    ) == {number.id: 12, opt.id: "бумага"}


def test_field_visibility_is_filtered_before_output() -> None:
    private = FieldDefinition(name="Внутренняя цена", kind="decimal")
    client = FieldDefinition(name="Тираж", kind="integer", visible_to={"internal", "client"})
    partner = FieldDefinition(name="Работа", kind="text", visible_to={"internal", "partner"})
    values = {private.id: "123.45", client.id: 100, partner.id: "Печать"}
    external = Actor(uuid4(), "client", frozenset({"orders.read", "orders.internal.read"}))
    assert [
        row["definition"]["id"]
        for row in visible_field_values(external, [private, client, partner], values)
    ] == [str(client.id)]
    external = Actor(uuid4(), "partner", frozenset({"orders.read", "orders.internal.read"}))
    assert [
        row["definition"]["id"]
        for row in visible_field_values(external, [private, client, partner], values)
    ] == [str(partner.id)]
    employee = Actor(uuid4(), "employee", frozenset({"orders.read", "orders.internal.read"}))
    assert len(visible_field_values(employee, [private, client, partner], values)) == 3
    minimal = Actor(uuid4(), "employee", frozenset({"orders.read"}))
    assert visible_field_values(minimal, [private, client, partner], values) == []


def test_external_kind_cannot_be_promoted_by_permissions() -> None:
    actor = Actor(uuid4(), "partner", frozenset({"orders.write"}))
    with pytest.raises(ApiFailure) as exc:
        actor.require("orders.write", internal=True)
    assert exc.value.status == 403


def test_m2_migration_compiles_postgresql_ddl() -> None:
    import importlib
    from io import StringIO

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    from da_core.inquiry_models import inquiries
    from da_core.material_models import document_links
    from da_core.order_models import metadata
    from da_core.partner_models import partner_tasks
    from da_core.production_models import order_stages
    from da_core.workspace_models import notification_inbox

    migration = importlib.import_module("da_core.migrations.versions.0002_m2")
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        migration.upgrade()
        importlib.import_module("da_core.migrations.versions.0003_m3").upgrade()
        importlib.import_module("da_core.migrations.versions.0004_m5").upgrade()
        importlib.import_module("da_core.migrations.versions.0005_m6").upgrade()
        importlib.import_module("da_core.migrations.versions.0006_partner_tasks").upgrade()
        importlib.import_module("da_core.migrations.versions.0007_inquiries").upgrade()
    ddl = output.getvalue()
    assert "CREATE TABLE da_core.orders" in ddl
    assert "ALTER TABLE da_core.idempotency_keys" in ddl
    assert "immutable_order_number_registry" in ddl
    assert "order_number_identity_fk" in ddl
    assert "jsonb_build_object" in ddl
    assert "CREATE TABLE da_core.workflow_versions" in ddl
    assert "workflow_version_immutable" in ddl
    assert "stage_dependency_source" in ddl
    assert "order_version_fk" in ddl
    assert "CREATE TABLE da_core.document_links" in ddl
    assert "immutable_document_identity" in ddl
    assert "approval_version_fk" in ddl
    assert "CREATE TABLE da_core.notification_outbox" in ddl
    assert "CREATE TABLE da_core.user_preferences" in ddl
    assert "immutable_notification_target_insert" in ddl
    assert notification_inbox in metadata.sorted_tables
    assert partner_tasks in metadata.sorted_tables
    assert order_stages in metadata.sorted_tables
    assert inquiries in metadata.sorted_tables
    assert "num_nonnulls(object_id,order_id,inquiry_id)=1" in ddl
    assert "document_task_version_identity" in ddl
    assert "CREATE TABLE da_core.partner_task_submissions" in ddl
    assert document_links in metadata.sorted_tables
    for table in metadata.sorted_tables:
        str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_patch_does_not_replace_or_expose_hidden_characteristics() -> None:
    from uuid import uuid4

    from da_core.errors import ApiFailure
    from da_core.orders_domain import Actor, FieldDefinition, merge_visible_definitions

    actor = Actor(uuid4(), "employee", frozenset({"orders.internal.read"}))
    first = FieldDefinition(name="Тираж", kind="integer")
    hidden = FieldDefinition(name="Клиенту", kind="text", visible_to={"client"})
    last = FieldDefinition(name="Бумага", kind="text")
    replacement = last.model_copy(update={"name": "Материал"})
    assert merge_visible_definitions(
        actor, [first, hidden, last], [first, replacement], {}, frozenset({first.id, last.id})
    ) == [first, hidden, replacement]
    assert merge_visible_definitions(actor, [first, hidden, last], [], {}, frozenset()) == [hidden]
    for incoming, values, ids in [
        ([hidden], {}, frozenset({hidden.id})),
        ([hidden], {}, frozenset()),
        (None, {hidden.id: "write"}, frozenset()),
    ]:
        with pytest.raises(ApiFailure) as error:
            merge_visible_definitions(actor, [first, hidden, last], incoming, values, ids)
        assert error.value.status == 422 and hidden.name not in error.value.message


def test_replayed_order_projection_checks_current_visibility(monkeypatch) -> None:
    import asyncio
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    from da_core import order_service
    from da_core.orders_domain import Actor, FieldDefinition

    actor = Actor(uuid4(), "employee", frozenset({"orders.read", "orders.internal.read"}))
    old = FieldDefinition(name="Скрыто позже", kind="text")
    removed = FieldDefinition(name="Удалено позже", kind="text")
    retained = FieldDefinition(name="Доступно", kind="text")
    now = datetime.now(UTC)
    snapshot = order_service.OrderSnapshot(
        id=uuid4(),
        number="DA-1",
        title="Тест",
        description="",
        source="",
        state="draft",
        created_by=actor.id,
        deadline_at=None,
        deadline_date=None,
        archived_at=None,
        deleted_at=None,
        revision=1,
        created_at=now,
        updated_at=now,
        parties=[],
        definitions=[old, removed, retained],
        values={old.id: "old-secret", removed.id: "removed-secret", retained.id: "visible"},
    )
    hidden = old.model_copy(update={"visible_to": {"client"}})
    conn = AsyncMock()
    conn.execute.return_value = [
        SimpleNamespace(id=hidden.id, definition=hidden.model_dump(mode="json")),
        SimpleNamespace(id=retained.id, definition=retained.model_dump(mode="json")),
    ]
    find = AsyncMock()
    monkeypatch.setattr(order_service, "find", find)
    result = asyncio.run(
        order_service.project_replay(conn, actor, snapshot, ZoneInfo("Europe/Moscow"))
    )
    find.assert_awaited_once_with(conn, actor, snapshot.id, lock=True)
    assert result.etag == snapshot.tag
    assert [v["value"] for v in result.data["characteristics"]] == ["visible"]
    assert "secret" not in repr(result.data)
