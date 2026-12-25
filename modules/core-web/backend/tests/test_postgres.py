"""Integration with a disposable PostgreSQL (no external services or real data)."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient

from da_core.app import create_app

ACTOR = str(uuid4())
PAYLOAD = {
    "name": "Печать",
    "stages": [
        {
            "name": "Подготовка",
            "externalStatus": "В работе",
            "position": 0,
        }
    ],
}
PERMISSIONS = ["workflows.read", "workflows.write"]
PORT = 55439
FAKE_PASSWORD = "ci-fixture-only"


@pytest.fixture(scope="module")
def postgres() -> Iterator[dict[str, str]]:
    pg_bin = os.getenv("DA_TEST_PG_BIN")
    if pg_bin is None:
        pytest.skip("DA_TEST_PG_BIN not set; the official CI image supplies PostgreSQL 17")
    binary = Path(pg_bin)
    with tempfile.TemporaryDirectory(prefix="da-pg-") as directory:
        root = Path(directory)
        data = root / "data"
        subprocess.run(
            [
                str(binary / "initdb"),
                "-D",
                str(data),
                "-U",
                "fixture_owner",
                "-A",
                "trust",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        log = root / "postgres.log"
        try:
            subprocess.run(
                [
                    str(binary / "pg_ctl"),
                    "-D",
                    str(data),
                    "-l",
                    str(log),
                    "-o",
                    f"-k {root} -c listen_addresses='' -p {PORT}",
                    "-w",
                    "start",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            sql = """
                CREATE ROLE da_core_migrate LOGIN;
                CREATE ROLE da_core LOGIN;
                CREATE SCHEMA da_core AUTHORIZATION da_core_migrate;
                REVOKE ALL ON SCHEMA public FROM PUBLIC;
                GRANT USAGE ON SCHEMA da_core TO da_core;
                ALTER DEFAULT PRIVILEGES FOR ROLE da_core_migrate IN SCHEMA da_core
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO da_core;
            """
            subprocess.run(
                [
                    str(binary / "psql"),
                    "-h",
                    str(root),
                    "-p",
                    str(PORT),
                    "-U",
                    "fixture_owner",
                    "-d",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    sql,
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            env = {
                "DA_DB_HOST": str(root),
                "DA_DB_PORT": str(PORT),
                "DA_DB_USER": "da_core_migrate",
                "DA_DB_PASSWORD": FAKE_PASSWORD,
                "DA_DB_NAME": "postgres",
                "DA_DB_SCHEMA": "da_core",
            }
            # Run the actual runtime entry point twice; the second run is a no-op.
            for _ in range(2):
                subprocess.run(
                    [sys.executable, "-m", "da_core.migrate"],
                    env={**os.environ, **env},
                    check=True,
                    timeout=30,
                )
            yield {**env, "DA_DB_USER": "da_core"}
        finally:
            subprocess.run(
                [str(binary / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                check=False,
                stdout=subprocess.DEVNULL,
            )


@pytest.fixture
def local_db(postgres: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for k, v in postgres.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "ci-service-token-not-production")
    return postgres


def auth_transport(*, allowed: bool = True, revoked: bool = False) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer fixture-session"
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": ACTOR,
                        "enabled": not revoked,
                        "kind": "employee",
                        "login": "fixture",
                        "displayName": "Fixture",
                        "roleIds": [],
                    },
                    "permissions": PERMISSIONS,
                },
            )
        assert request.url.path == "/internal/v1/auth/check"
        assert request.headers["X-Service-Token"] == "ci-service-token-not-production"
        assert json.loads(request.content)["action"] in PERMISSIONS
        return httpx.Response(200, json={"allowed": allowed, "userId": ACTOR})

    return httpx.MockTransport(respond)


async def query(env: dict[str, str], sql: str, *args, owner: bool = False):
    connection = await asyncpg.connect(
        host=env["DA_DB_HOST"],
        port=int(env["DA_DB_PORT"]),
        user="fixture_owner" if owner else env["DA_DB_USER"],
        database=env["DA_DB_NAME"],
        password=env["DA_DB_PASSWORD"],
    )
    try:
        if sql.lstrip().upper().startswith("SELECT"):
            return await connection.fetch(sql, *args)
        await connection.execute(sql, *args)
        return []
    finally:
        await connection.close()


def execute(env: dict[str, str], sql: str, *args, owner: bool = False):
    return asyncio.run(query(env, sql, *args, owner=owner))


def request_headers(key: str = "fixture-create-0001") -> dict[str, str]:
    return {"Authorization": "Bearer fixture-session", "Idempotency-Key": key}


def test_commit_replay_read_history_outbox(local_db: dict[str, str], tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>DA</html>")
    with TestClient(create_app(tmp_path, auth_transport=auth_transport())) as client:
        assert client.get("/health").json() == {"status": "ok"}
        response = client.post("/api/v1/workflows", json=PAYLOAD, headers=request_headers())
        assert response.status_code == 201, response.text
        workflow_id = response.json()["id"]
        assert response.headers["Location"] == f"/api/v1/workflows/{workflow_id}"
        assert (
            client.get(response.headers["Location"], headers=request_headers()).json()
            == response.json()
        )
        replay = client.post("/api/v1/workflows", json=PAYLOAD, headers=request_headers())
        assert (replay.status_code, replay.json(), replay.headers["ETag"]) == (
            201,
            response.json(),
            response.headers["ETag"],
        )
        conflict = client.post(
            "/api/v1/workflows",
            json={**PAYLOAD, "name": "Другое"},
            headers=request_headers(),
        )
        assert conflict.status_code == 422
        assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    from uuid import UUID

    rows = execute(
        local_db,
        "SELECT actor_id, correlation_id, action, snapshot FROM da_core.workflow_history "
        "WHERE workflow_id=$1",
        UUID(workflow_id),
    )
    assert len(rows) == 1
    assert str(rows[0]["actor_id"]) == ACTOR
    assert str(rows[0]["correlation_id"]) == response.headers["X-Request-ID"]
    assert rows[0]["action"] == "workflow.create"
    assert json.loads(rows[0]["snapshot"]) == response.json()
    events = execute(
        local_db,
        "SELECT actor_id, correlation_id, occurred_at, delivered_at, event_id "
        "FROM da_core.outbox_events WHERE object_id=$1",
        UUID(workflow_id),
    )
    assert len(events) == 1
    assert str(events[0]["actor_id"]) == ACTOR
    assert str(events[0]["correlation_id"]) == response.headers["X-Request-ID"]
    assert events[0]["occurred_at"].tzinfo is not None
    assert events[0]["delivered_at"] is None
    with pytest.raises(asyncpg.PostgresError, match="Business history is immutable"):
        execute(
            local_db, "DELETE FROM da_core.workflow_history WHERE workflow_id=$1", UUID(workflow_id)
        )
    # Replay is not an authorization bypass after the user is revoked.
    with TestClient(create_app(tmp_path, auth_transport=auth_transport(revoked=True))) as client:
        assert (
            client.post("/api/v1/workflows", json=PAYLOAD, headers=request_headers()).status_code
            == 403
        )


def test_inflight_conflict(local_db: dict[str, str], tmp_path: Path) -> None:
    key = "fixture-concurrent-key"
    operation = "POST /api/v1/workflows"
    keyhash = hashlib.sha256(key.encode()).hexdigest()
    lock = int.from_bytes(
        hashlib.sha256(f"{ACTOR}:{operation}:{keyhash}".encode()).digest()[:8],
        "big",
        signed=True,
    )

    async def hold_and_request() -> None:
        connection = await asyncpg.connect(
            host=local_db["DA_DB_HOST"],
            port=PORT,
            user="da_core",
            database="postgres",
        )
        try:
            async with connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock($1)", lock)
                app = create_app(tmp_path, auth_transport=auth_transport())
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app),
                        base_url="http://fixture",
                    ) as client:
                        result = await client.post(
                            "/api/v1/workflows",
                            json=PAYLOAD,
                            headers=request_headers(key),
                        )
                        assert result.status_code == 409
                        assert result.json()["code"] == "REQUEST_IN_PROGRESS"
        finally:
            await connection.close()

    asyncio.run(hold_and_request())
    with TestClient(create_app(tmp_path, auth_transport=auth_transport())) as client:
        assert (
            client.post("/api/v1/workflows", json=PAYLOAD, headers=request_headers(key)).status_code
            == 201
        )


def test_rollback_all_writes_if_outbox_fails(local_db: dict[str, str], tmp_path: Path) -> None:
    fields = (
        "workflow_templates",
        "workflow_draft_stages",
        "workflow_history",
        "outbox_events",
        "idempotency_keys",
    )

    def counts() -> tuple[int, ...]:
        return tuple(
            execute(local_db, f"SELECT count(*) FROM da_core.{table}")[0][0] for table in fields
        )

    before = counts()
    # Deliberately fail one write inside the real fixture transaction.
    execute(
        local_db,
        """
        CREATE FUNCTION da_core.test_fail_outbox() RETURNS trigger LANGUAGE plpgsql
            AS $$ BEGIN RAISE EXCEPTION 'fixture failure'; END; $$;
        CREATE TRIGGER test_fail_outbox BEFORE INSERT ON da_core.outbox_events
            FOR EACH ROW EXECUTE FUNCTION da_core.test_fail_outbox();
    """,
        owner=True,
    )
    try:
        with TestClient(create_app(tmp_path, auth_transport=auth_transport())) as client:
            response = client.post(
                "/api/v1/workflows",
                json=PAYLOAD,
                headers=request_headers("fixture-rollback-001"),
            )
            assert response.status_code == 503
            assert "fixture failure" not in response.text
        assert counts() == before
    finally:
        execute(
            local_db,
            """
            DROP TRIGGER test_fail_outbox ON da_core.outbox_events;
            DROP FUNCTION da_core.test_fail_outbox();
        """,
            owner=True,
        )


def test_concurrent_retries_only_persist_one_workflow(
    local_db: dict[str, str], tmp_path: Path
) -> None:
    key = "fixture-concurrent-actual"
    keyhash = hashlib.sha256(key.encode()).hexdigest()

    async def concurrent_requests() -> None:
        app = create_app(tmp_path, auth_transport=auth_transport())
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://fixture",
            ) as client:
                first, second = await asyncio.gather(
                    *[
                        client.post(
                            "/api/v1/workflows",
                            json=PAYLOAD,
                            headers=request_headers(key),
                        )
                        for _ in range(2)
                    ]
                )
                assert {first.status_code, second.status_code} <= {201, 409}
                assert 201 in (first.status_code, second.status_code)
                existing = first if first.status_code == 201 else second
                replay = await client.post(
                    "/api/v1/workflows",
                    json=PAYLOAD,
                    headers=request_headers(key),
                )
                assert replay.status_code == 201
                assert replay.json() == existing.json()
                if first.status_code == second.status_code == 201:
                    assert first.json() == second.json()

    asyncio.run(concurrent_requests())
    assert (
        len(
            execute(
                local_db,
                "SELECT object_id FROM da_core.idempotency_keys WHERE key_hash=$1",
                keyhash,
            )
        )
        == 1
    )


def test_m2_atomic_numbers_and_retry(local_db: dict[str, str]) -> None:
    from datetime import UTC, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft

    actor = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.write",
                "orders.internal.read",
            }
        ),
    )

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            service = OrderService(
                engine, ZoneInfo("Europe/Moscow"), lambda: datetime(2030, 3, 10, tzinfo=UTC)
            )
            draft = OrderDraft(title="Конкурентный заказ")
            results = await asyncio.gather(
                *[
                    service.create(actor, f"m2-concurrent-{i:04d}", draft, uuid4())
                    for i in range(10)
                ]
            )
            assert len({order.data["number"] for order in results}) == 10
            assert len({order.data["id"] for order in results}) == 10
            repeated = await service.create(actor, "m2-concurrent-0000", draft, uuid4())
            assert repeated == results[0]
            with pytest.raises(ApiFailure) as conflicting:
                await service.create(
                    actor, "m2-concurrent-0000", OrderDraft(title="Другое"), uuid4()
                )
            assert conflicting.value.status == 422
            with pytest.raises(ApiFailure) as revoked:
                await service.create(
                    Actor(actor.id, "employee", frozenset()), "m2-concurrent-0000", draft, uuid4()
                )
            assert revoked.value.status == 403
            saved = await query(
                local_db,
                "SELECT count(*) FROM da_core.order_history WHERE order_id=$1",
                UUID(repeated.data["id"]),
            )
            assert saved[0][0] == 1
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m2_fields_optimistic_edit_visibility_copy_archive_delete(local_db: dict[str, str]) -> None:
    from datetime import date
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.order_service import OrderService
    from da_core.orders_domain import (
        Actor,
        CopySelection,
        FieldDefinition,
        OrderDraft,
        OrderPatch,
        OrderSearch,
        VerifiedParty,
    )

    employee = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.write",
                "orders.internal.read",
                "orders.archive",
                "orders.delete",
                "orders.participants.manage",
            }
        ),
    )
    customer = Actor(uuid4(), "client", frozenset({"orders.read", "orders.internal.read"}))
    other = Actor(uuid4(), "administrator", employee.permissions)
    field = FieldDefinition(
        name="Тираж", kind="integer", required=True, visible_to={"internal", "client"}
    )
    internal = FieldDefinition(name="Служебное поле", kind="text")

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            service = OrderService(engine, ZoneInfo("Europe/Moscow"))
            draft = OrderDraft(
                title="Отдельный заказ M2",
                description="Только сотрудникам",
                deadline_date=date(2027, 1, 15),
            )
            created = await service.create(
                employee,
                "m2-details-create-01",
                draft,
                uuid4(),
                definitions=[field, internal],
                values={field.id: 150, internal.id: "Секрет"},
                verified_parties=[VerifiedParty(customer.id, "client")],
                confirm_required=True,
            )
            order_id = UUID(created.data["id"])
            external = await service.get(customer, order_id)
            assert "description" not in external.data
            assert "clientId" not in external.data
            assert len(external.data["characteristics"]) == 1
            assert external.data["characteristics"][0]["value"] == 150
            assert "visible_to" not in external.data["characteristics"][0]["definition"]
            with pytest.raises(ApiFailure) as hidden:
                await service.get(other, order_id)
            assert hidden.value.status == 404
            assert (await service.list(other, OrderSearch(q="Отдельный")))["totalItems"] == 0
            assert (await service.list(customer, OrderSearch(q="Отдельный")))["totalItems"] == 1
            assert (await service.list(customer, OrderSearch(q="Только сотрудникам")))[
                "totalItems"
            ] == 0
            with pytest.raises(ApiFailure) as forbidden_filter:
                await service.list(customer, OrderSearch(assignee_id=employee.id))
            assert forbidden_filter.value.status == 403
            with pytest.raises(ApiFailure) as missing:
                await service.patch(
                    employee,
                    order_id,
                    "m2-details-patch-000",
                    None,
                    OrderPatch(title="Новое"),
                    uuid4(),
                )
            assert missing.value.status == 428
            patched = await service.patch(
                employee,
                order_id,
                "m2-details-patch-001",
                created.etag,
                OrderPatch(title="Новое", deadline_date=None),
                uuid4(),
                values={field.id: 200},
                confirm_required=True,
            )
            assert patched.data["number"] == created.data["number"]
            assert patched.data["deadlineDate"] is None
            assert patched.etag != created.etag
            with pytest.raises(ApiFailure) as stale:
                await service.patch(
                    employee,
                    order_id,
                    "m2-details-patch-002",
                    created.etag,
                    OrderPatch(title="Старая редакция"),
                    uuid4(),
                )
            assert stale.value.status == 412
            assert (await service.get(employee, order_id)).data["title"] == "Новое"
            replay = await service.patch(
                employee,
                order_id,
                "m2-details-patch-001",
                created.etag,
                OrderPatch(title="Новое", deadline_date=None),
                uuid4(),
                values={field.id: 200},
                confirm_required=True,
            )
            assert replay == patched
            copied = await service.copy(
                employee,
                order_id,
                "m2-details-copy-0001",
                CopySelection(fields={"title", "characteristics"}),
                uuid4(),
            )
            copy_id = UUID(copied.data["id"])
            assert copied.data["number"] != created.data["number"]
            assert copied.data["clientId"] is None
            assert copied.data["description"] == ""
            assert copied.data["workflowId"] is None
            assert len(copied.data["characteristics"]) == 2
            assert copied.data["characteristics"][0]["definition"]["id"] != str(field.id)
            assert (
                await query(
                    local_db,
                    "SELECT count(*) FROM da_core.order_history WHERE order_id=$1",
                    copy_id,
                )
            )[0][0] == 1
            with pytest.raises(ApiFailure) as protected:
                await service.lifecycle(
                    employee, order_id, "m2-details-delete-001", patched.etag, uuid4(), remove=True
                )
            assert protected.value.status == 409
            revoked = await service.patch(
                employee,
                order_id,
                "m2-details-revoke-01",
                patched.etag,
                OrderPatch(),
                uuid4(),
                verified_parties=[],
            )
            with pytest.raises(ApiFailure) as gone:
                await service.get(customer, order_id)
            assert gone.value.status == 404
            archived = await service.lifecycle(
                employee, order_id, "m2-details-archive-01", revoked.etag, uuid4(), remove=False
            )
            assert archived is not None and archived.data["archived"]
            assert (await service.list(employee, OrderSearch(q="Новое")))["totalItems"] == 1
            assert (await service.list(employee, OrderSearch(q="Новое", archived=True)))[
                "totalItems"
            ] == 1
            assert (await service.get(employee, order_id)).data["number"] == created.data["number"]
            assert (
                await service.lifecycle(
                    employee, copy_id, "m2-details-delete-002", copied.etag, uuid4(), remove=True
                )
                is None
            )
            assert (
                await service.lifecycle(
                    employee, copy_id, "m2-details-delete-002", copied.etag, uuid4(), remove=True
                )
                is None
            )
            with pytest.raises(ApiFailure) as deleted:
                await service.get(employee, copy_id)
            assert deleted.value.status == 404
            ledger = await query(
                local_db,
                "SELECT number FROM da_core.order_number_registry WHERE order_id=$1",
                copy_id,
            )
            assert ledger[0]["number"] == copied.data["number"]
            assert (
                await query(
                    local_db,
                    "SELECT count(*) FROM da_core.order_history WHERE order_id=$1",
                    copy_id,
                )
            )[0][0] == 2
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m2_number_configuration_and_period_switch_no_reuse(local_db: dict[str, str]) -> None:
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, NumberPolicy, OrderDraft

    actor = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.write",
                "orders.internal.read",
                "orders.numbering.manage",
            }
        ),
    )

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            service = OrderService(
                engine, ZoneInfo("Europe/Moscow"), lambda: datetime(2031, 1, 1, tzinfo=UTC)
            )
            original, rev = await service.read_number_policy(actor)
            policy = NumberPolicy(prefix="FIXTURE", year=True, month=False, reset="never", width=4)
            rev2 = await service.configure_numbering(actor, policy, rev, uuid4())
            with pytest.raises(ApiFailure) as stale:
                await service.configure_numbering(actor, policy, rev, uuid4())
            assert stale.value.status == 412
            first = await service.create(
                actor, "m2-policy-example-01", OrderDraft(title="First"), uuid4()
            )
            yearly = policy.model_copy(update={"reset": "year"})
            rev3 = await service.configure_numbering(actor, yearly, rev2, uuid4())
            second = await service.create(
                actor, "m2-policy-example-02", OrderDraft(title="Second"), uuid4()
            )
            assert first.data["number"] != second.data["number"]
            assert second.data["number"].startswith("FIXTURE-2031-")
            await service.configure_numbering(actor, original, rev3, uuid4())
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m2_template_field_definitions_version_snapshot(local_db: dict[str, str]) -> None:
    from uuid import uuid4

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.orders_domain import Actor, FieldDefinition
    from da_core.template_fields import (
        read_template_fields,
        replace_template_fields,
        snapshot_definitions,
    )
    from da_core.workflows import WorkflowInput, create_workflow, get_workflow

    actor = Actor(uuid4(), "employee", frozenset({"workflows.read", "workflows.write"}))

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            workflow, tag = await create_workflow(
                engine,
                actor.id,
                "m2-template-fields-01",
                WorkflowInput.model_validate(PAYLOAD),
                uuid4(),
            )
            definition = FieldDefinition(name="Тираж", kind="integer", required=True)
            result = await replace_template_fields(
                engine,
                actor,
                workflow.id,
                "m2-template-fields-02",
                tag,
                [definition],
                uuid4(),
            )
            assert result.tag != tag
            assert (await get_workflow(engine, workflow.id))[1] == result.tag
            assert (await read_template_fields(engine, actor, workflow.id)) == result
            repeated = await replace_template_fields(
                engine,
                actor,
                workflow.id,
                "m2-template-fields-02",
                tag,
                [definition],
                uuid4(),
            )
            assert repeated == result
            snapshot = snapshot_definitions(result.definitions)
            assert snapshot[0].id != definition.id
            assert snapshot[0].template_definition_id == definition.id
            changed = definition.model_copy(update={"name": "Количество"})
            await replace_template_fields(
                engine,
                actor,
                workflow.id,
                "m2-template-fields-03",
                result.tag,
                [changed],
                uuid4(),
            )
            assert snapshot[0].name == "Тираж"
            assert (await read_template_fields(engine, actor, workflow.id)).definitions[
                0
            ].name == "Количество"
            with pytest.raises(ApiFailure) as denied:
                await read_template_fields(
                    engine, Actor(uuid4(), "client", actor.permissions), workflow.id
                )
            assert denied.value.status == 403
        finally:
            await engine.dispose()

    asyncio.run(scenario())
