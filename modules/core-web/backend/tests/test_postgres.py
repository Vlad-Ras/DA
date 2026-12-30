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
    monkeypatch.setenv("DA_A_TO_D_TOKEN", "ci-service-token-not-production")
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
    with TestClient(
        create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
    ) as client:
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
    with TestClient(
        create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport(revoked=True))
    ) as client:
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
                app = create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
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
    with TestClient(
        create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
    ) as client:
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
        with TestClient(
            create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
        ) as client:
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
        app = create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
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
            rev2 = await service.configure_numbering(
                actor, policy, rev, uuid4(), key="m2-policy-update-001"
            )
            with pytest.raises(ApiFailure) as stale:
                await service.configure_numbering(
                    actor, policy, rev, uuid4(), key="m2-policy-update-002"
                )
            assert stale.value.status == 412
            first = await service.create(
                actor, "m2-policy-example-01", OrderDraft(title="First"), uuid4()
            )
            yearly = policy.model_copy(update={"reset": "year"})
            rev3 = await service.configure_numbering(
                actor, yearly, rev2, uuid4(), key="m2-policy-update-003"
            )
            second = await service.create(
                actor, "m2-policy-example-02", OrderDraft(title="Second"), uuid4()
            )
            assert first.data["number"] != second.data["number"]
            assert second.data["number"].startswith("FIXTURE-2031-")
            await service.configure_numbering(
                actor, original, rev3, uuid4(), key="m2-policy-update-004"
            )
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


def test_m2_real_http_cycle_and_verified_membership(
    local_db: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import yaml
    from test_contract import CONTRACT, validate_response

    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    owner_id, client_id, partner_id, other_id = (str(uuid4()) for _ in range(4))
    permissions = [
        "orders.read",
        "orders.write",
        "orders.archive",
        "orders.delete",
        "orders.internal.read",
        "orders.history.read",
        "orders.participants.manage",
        "orders.numbering.manage",
        "workflows.read",
        "workflows.write",
    ]
    principals = {
        "employee": {
            "id": owner_id,
            "kind": "employee",
            "permissions": permissions,
            "enabled": True,
        },
        "customer": {
            "id": client_id,
            "kind": "client",
            "permissions": ["orders.read"],
            "enabled": True,
        },
        "partner": {
            "id": partner_id,
            "kind": "partner",
            "permissions": ["orders.read"],
            "enabled": True,
        },
        "administrator": {
            "id": other_id,
            "kind": "administrator",
            "permissions": permissions,
            "enabled": True,
        },
    }
    by_id = {p["id"]: p for p in principals.values()}
    lookups = []
    monkeypatch.setenv("DA_D_TO_A_TOKEN", "fixture-d-to-a")
    monkeypatch.setenv("DA_INTERNAL_TOKEN", "legacy-common-fixture")

    def d(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/internal/v1/users/"):
            assert request.headers["X-Service-Token"] == "ci-service-token-not-production"
            assert "Authorization" not in request.headers
            uid = request.url.path.split("/")[4]
            lookups.append(uid)
            p = by_id.get(uid)
            if p is None:
                return httpx.Response(404)
            return httpx.Response(200, json={k: p[k] for k in ("id", "kind", "enabled")})
        token = request.headers["Authorization"].split()[1]
        p = principals[token]
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": p["id"],
                        "kind": p["kind"],
                        "enabled": p["enabled"],
                        "login": "fixture",
                        "displayName": "Fixture",
                        "roleIds": [],
                    },
                    "permissions": p["permissions"],
                },
            )
        assert request.url.path == "/internal/v1/auth/check"
        assert request.headers["X-Service-Token"] == "ci-service-token-not-production"
        message = json.loads(request.content)
        assert message["objectId"] is None and message["orderId"] is None
        return httpx.Response(
            200, json={"allowed": message["action"] in p["permissions"], "userId": p["id"]}
        )

    def headers(
        token: str = "employee", key: str = "fixture-http-create-0001", etag: str | None = None
    ) -> dict[str, str]:
        result = {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
        if etag is not None:
            result["If-Match"] = etag
        return result

    body = {
        "title": "HTTP M2",
        "description": "Не для клиента",
        "clientId": client_id,
        "partnerIds": [partner_id],
        "deadlineDate": "2030-01-02",
        "confirmRequired": True,
        "characteristics": [
            {
                "definition": {
                    "name": "Тираж",
                    "kind": "integer",
                    "required": True,
                    "visibleTo": ["internal", "client"],
                },
                "value": 42,
            }
        ],
    }
    with TestClient(
        create_app(tmp_path, auth_transport=httpx.MockTransport(d), run_outbox_worker=False)
    ) as client:
        created = client.post("/api/v1/orders", json=body, headers=headers())
        assert created.status_code == 201, created.text
        validate_response(contract, "/api/v1/orders", "post", 201, created.json())
        assert len(lookups) == 2
        order_id = created.json()["id"]
        url = created.headers["Location"]
        tag = created.headers["ETag"]
        principals["customer"]["enabled"] = False
        replay = client.post("/api/v1/orders", json=body, headers=headers())
        assert replay.status_code == 201 and replay.json() == created.json()
        assert len(lookups) == 2  # replay did not reassign the disabled participant
        failed = client.post(
            "/api/v1/orders", json=body, headers=headers(key="fixture-http-create-fail")
        )
        assert failed.status_code == 422
        principals["customer"]["enabled"] = True
        customer = client.get(url, headers=headers("customer"))
        assert customer.status_code == 200
        validate_response(contract, "/api/v1/orders/{id}", "get", 200, customer.json())
        assert "description" not in customer.json()
        assert len(customer.json()["characteristics"]) == 1
        partner = client.get(url, headers=headers("partner"))
        assert (
            partner.status_code == 404
        )  # M6 partner works in exact task scope, not the order card.
        assert client.get(url, headers=headers("administrator")).status_code == 404
        assert (
            client.get("/api/v1/orders", headers=headers("administrator")).json()["totalItems"] == 0
        )
        assert (
            client.get(
                "/api/v1/orders", params={"clientId": client_id}, headers=headers("customer")
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/orders", params={"stageId": str(uuid4())}, headers=headers()
            ).json()["totalItems"]
            == 0
        )
        current_field = created.json()["characteristics"][0]["definition"]
        current_field.pop("templateDefinitionId", None)
        patch = {
            "title": "HTTP M2 revised",
            "characteristics": [
                {"definition": current_field, "value": 43},
                {
                    "definition": {
                        "name": "Материал",
                        "kind": "text",
                        "required": False,
                        "visibleTo": ["internal"],
                    },
                    "value": "бумага",
                },
            ],
        }
        changed = client.patch(
            url, json=patch, headers=headers(key="fixture-http-patch-0001", etag=tag)
        )
        assert changed.status_code == 200, changed.text
        validate_response(contract, "/api/v1/orders/{id}", "patch", 200, changed.json())
        assert (
            client.patch(
                url, json=patch, headers=headers(key="fixture-http-patch-0001", etag=tag)
            ).json()
            == changed.json()
        )
        assert (
            client.patch(
                url,
                json={"title": "Outdated"},
                headers=headers(key="fixture-http-patch-0002", etag=tag),
            ).status_code
            == 412
        )
        tag = changed.headers["ETag"]
        member_route = f"/internal/v1/orders/{order_id}/access/{client_id}"
        assert (
            client.get(
                member_route, headers={"X-Service-Token": "legacy-common-fixture"}
            ).status_code
            == 403
        )
        member = client.get(member_route, headers={"X-Service-Token": "fixture-d-to-a"})
        assert member.json()["kinds"] == ["client"]
        validate_response(
            contract, "/internal/v1/orders/{id}/access/{userId}", "get", 200, member.json()
        )
        assert (
            client.delete(
                url, headers=headers(key="fixture-http-protected-del", etag=tag)
            ).status_code
            == 409
        )
        copied = client.post(
            url + "/copy",
            json={"fields": ["title", "characteristics"]},
            headers=headers(key="fixture-http-copy-0001"),
        )
        assert copied.status_code == 201, copied.text
        validate_response(contract, "/api/v1/orders/{id}/copy", "post", 201, copied.json())
        assert copied.json()["number"] != created.json()["number"]
        copy_url = copied.headers["Location"]
        assert (
            client.delete(
                copy_url,
                headers=headers(key="fixture-http-delete-0001", etag=copied.headers["ETag"]),
            ).status_code
            == 204
        )
        assert (
            client.delete(
                copy_url,
                headers=headers(key="fixture-http-delete-0001", etag=copied.headers["ETag"]),
            ).status_code
            == 204
        )
        assert client.get(copy_url, headers=headers()).status_code == 404
        changed = client.put(
            url + "/participants",
            json=[],
            headers=headers(key="fixture-http-members-0001", etag=tag),
        )
        assert changed.status_code == 200 and changed.json() == []
        assert client.get(url, headers=headers("customer")).status_code == 404
        assert (
            client.get(member_route, headers={"X-Service-Token": "fixture-d-to-a"}).json()["kinds"]
            == []
        )
        archived = client.post(
            url + "/archive",
            headers=headers(key="fixture-http-archive-0001", etag=changed.headers["ETag"]),
        )
        assert archived.status_code == 200 and archived.json()["archived"]
        validate_response(contract, "/api/v1/orders/{id}/archive", "post", 200, archived.json())
        hist = client.get(url + "/history", headers=headers())
        assert hist.status_code == 200 and hist.json()["totalItems"] == 4
        validate_response(contract, "/api/v1/orders/{id}/history", "get", 200, hist.json())
        settings_url = "/api/v1/orders/numbering-settings"
        settings = client.get(settings_url, headers=headers())
        assert settings.status_code == 200
        validate_response(contract, settings_url, "get", 200, settings.json())
        policy = {**settings.json(), "prefix": "HTTP-FIXTURE"}
        changed_policy = client.patch(
            settings_url,
            json=policy,
            headers=headers(key="fixture-http-policy-001", etag=settings.headers["ETag"]),
        )
        assert changed_policy.status_code == 200, changed_policy.text
        validate_response(contract, settings_url, "patch", 200, changed_policy.json())
        assert (
            client.patch(
                settings_url,
                json=policy,
                headers=headers(key="fixture-http-policy-001", etag=settings.headers["ETag"]),
            ).headers["ETag"]
            == changed_policy.headers["ETag"]
        )
        assert (
            client.patch(
                settings_url,
                json=settings.json(),
                headers=headers(key="fixture-http-policy-002", etag=changed_policy.headers["ETag"]),
            ).status_code
            == 200
        )
        workflow = client.post(
            "/api/v1/workflows", json=PAYLOAD, headers=headers(key="fixture-http-workflow-01")
        )
        assert workflow.status_code == 201
        field_url = workflow.headers["Location"] + "/field-definitions"
        fields = [
            {
                "name": "Материал",
                "kind": "select",
                "required": True,
                "visibleTo": ["internal"],
                "choices": ["бумага", "картон"],
            }
        ]
        saved = client.put(
            field_url,
            json=fields,
            headers=headers(key="fixture-http-workflow-fields-01", etag=workflow.headers["ETag"]),
        )
        assert saved.status_code == 200, saved.text
        validate_response(
            contract, "/api/v1/workflows/{id}/field-definitions", "put", 200, saved.json()
        )
        assert (
            client.put(
                field_url,
                json=fields,
                headers=headers(
                    key="fixture-http-workflow-fields-01", etag=workflow.headers["ETag"]
                ),
            ).json()
            == saved.json()
        )
        assert client.get(field_url, headers=headers()).json() == saved.json()


def test_outbox_retry_same_event_and_exact_receipt(local_db: dict[str, str]) -> None:
    from datetime import UTC, datetime, timedelta

    from da_core.audit_delivery import dispatch_once
    from da_core.auth import AuthClient
    from da_core.db import runtime_engine

    event, actor, correlation, obj, audit_id = (uuid4() for _ in range(5))
    occurred = datetime(2000, 1, 1, tzinfo=UTC)
    execute(
        local_db,
        """INSERT INTO da_core.outbox_events(
        event_id,actor_id,object_type,object_id,action,result,occurred_at,correlation_id,next_attempt_at)
        VALUES($1,$2,'order',$3,'order.create','success',$4,$5,$4)
    """,
        event,
        actor,
        obj,
        occurred,
        correlation,
    )
    seen = []

    def d(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/v1/audit/events"
        assert request.headers["X-Service-Token"] == "ci-service-token-not-production"
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        seen.append(body)
        if len(seen) == 1:
            # D may have accepted, but transport dropped the response.
            raise httpx.ReadTimeout("fixture lost response", request=request)
        receipt = {
            "eventId": body["eventId"],
            "auditId": str(audit_id),
            "actorId": body["actorId"],
            "occurredAt": body["occurredAt"],
            "correlationId": body["correlationId"],
            "service": "core-web",
        }
        if len(seen) == 2:
            receipt["correlationId"] = str(uuid4())
        return httpx.Response(200, json=receipt)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            auth = AuthClient(httpx.MockTransport(d))
            assert await dispatch_once(engine, auth, now=occurred)
            assert not await dispatch_once(engine, auth, now=occurred + timedelta(seconds=1))
            assert await dispatch_once(engine, auth, now=occurred + timedelta(seconds=2))
            row = (
                await query(
                    local_db,
                    "SELECT attempts,delivered_at FROM da_core.outbox_events WHERE event_id=$1",
                    event,
                )
            )[0]
            assert row["attempts"] == 2 and row["delivered_at"] is None
            assert await dispatch_once(engine, auth, now=occurred + timedelta(seconds=6))
            row = (
                await query(
                    local_db,
                    "SELECT attempts,delivered_at FROM da_core.outbox_events WHERE event_id=$1",
                    event,
                )
            )[0]
            assert row["attempts"] == 3 and row["delivered_at"] is not None
            assert seen[0] == seen[1] == seen[2]
            assert seen[0]["eventId"] == str(event)
            assert not await dispatch_once(engine, auth, now=occurred + timedelta(seconds=10))
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m3_published_version_is_immutable_and_idempotent(local_db: dict[str, str]) -> None:
    from uuid import UUID

    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    from da_core.db import runtime_engine
    from da_core.orders_domain import Actor, FieldDefinition
    from da_core.production_versions import get_version, publish_version, versions
    from da_core.template_fields import replace_template_fields
    from da_core.workflows import WorkflowInput, create_workflow

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        actor = Actor(UUID(ACTOR), "employee", frozenset(PERMISSIONS))
        try:
            draft, tag = await create_workflow(
                engine, actor.id, uuid4().hex, WorkflowInput.model_validate(PAYLOAD), uuid4()
            )
            version_key = uuid4().hex
            first = await publish_version(engine, actor, draft.id, version_key, tag, uuid4())
            assert first.version == 1
            assert (
                await publish_version(engine, actor, draft.id, version_key, tag, uuid4()) == first
            )
            definitions = await replace_template_fields(
                engine,
                actor,
                draft.id,
                uuid4().hex,
                first.tag,
                [FieldDefinition(name="Тираж", kind="integer")],
                uuid4(),
            )
            second = await publish_version(
                engine, actor, draft.id, uuid4().hex, definitions.tag, uuid4()
            )
            assert second.version == 2 and len(second.field_definitions) == 1
            assert await get_version(engine, actor, draft.id, first.id) == first
            assert not first.field_definitions
            with pytest.raises(DBAPIError):
                async with engine.begin() as conn:
                    await conn.execute(
                        update(versions).where(versions.c.id == first.id).values(version=99)
                    )
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m3_parallel_claim_rework_delivery_correction_and_revoke(local_db: dict[str, str]) -> None:
    from datetime import date
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, OrderPatch, VerifiedParty
    from da_core.production_service import ProductionService, StageMutation
    from da_core.production_versions import publish_version
    from da_core.workflows import WorkflowInput, create_workflow

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        perms = frozenset(
            {
                "workflows.read",
                "workflows.write",
                "orders.read",
                "orders.internal.read",
                "orders.write",
                "orders.history.read",
                "orders.stages.manage",
                "orders.stages.execute",
                "orders.stages.assign",
                "orders.lifecycle.manage",
                "orders.defect.manage",
                "orders.participants.manage",
                "orders.delete",
            }
        )
        owner = Actor(uuid4(), "employee", perms)
        second = Actor(uuid4(), "employee", perms)
        stranger = Actor(uuid4(), "administrator", perms)
        orders_service = OrderService(engine, ZoneInfo("Europe/Moscow"))
        production = ProductionService(orders_service)

        def key() -> str:
            return uuid4().hex

        try:
            draft, tag = await create_workflow(
                engine,
                owner.id,
                key(),
                WorkflowInput.model_validate(
                    {
                        "name": "Граф",
                        "stages": [
                            {
                                "name": "Первый",
                                "position": 0,
                                "externalStatus": "Печать",
                                "dependsOnPositions": [],
                            },
                            {
                                "name": "Независимый",
                                "position": 1,
                                "externalStatus": "В работе",
                                "dependsOnPositions": [],
                            },
                            {
                                "name": "Зависимый",
                                "position": 2,
                                "externalStatus": "В работе",
                                "dependsOnPositions": [0],
                            },
                        ],
                    }
                ),
                uuid4(),
            )
            version = await publish_version(engine, owner, draft.id, key(), tag, uuid4())
            order = await orders_service.create(
                owner,
                key(),
                OrderDraft(title="M3 graph"),
                uuid4(),
                verified_parties=[VerifiedParty(second.id, "employee")],
            )
            oid = UUID(order.data["id"])
            applied = await production.apply_version(
                owner, oid, draft.id, version.id, key(), order.etag, uuid4()
            )
            stages, _, _, etag = await production.list_stages(owner, oid, 1, 20)
            a, b, c = stages
            assert [s.state for s in stages] == ["ready", "ready", "pending"]
            assert applied.etag == etag
            with pytest.raises(ApiFailure) as unauthorized:
                await production.list_stages(stranger, oid, 1, 20)
            assert unauthorized.value.status == 404
            active = await production.order_command(owner, oid, "start", key(), etag, uuid4())
            with pytest.raises(ApiFailure):
                await production.stage_command(
                    owner, oid, c.id, "claim", key(), active.etag, uuid4()
                )
            claim_keys = [key(), key()]
            race = await asyncio.gather(
                production.stage_command(
                    owner, oid, a.id, "claim", claim_keys[0], active.etag, uuid4()
                ),
                production.stage_command(
                    second, oid, a.id, "claim", claim_keys[1], active.etag, uuid4()
                ),
                return_exceptions=True,
            )
            wins = [r for r in race if isinstance(r, StageMutation)]
            losers = [r for r in race if isinstance(r, ApiFailure)]
            assert len(wins) == 1 and len(losers) == 1 and losers[0].status in (409, 412)
            winner = owner if wins[0].stage.assignee_id == owner.id else second
            other = second if winner == owner else owner
            replay = await production.stage_command(
                winner,
                oid,
                a.id,
                "claim",
                claim_keys[0 if winner == owner else 1],
                active.etag,
                uuid4(),
            )
            assert replay == wins[0] and replay.stage.accepted
            with pytest.raises(ApiFailure):
                await production.stage_command(
                    other, oid, a.id, "claim", key(), replay.tag, uuid4()
                )

            async def finish(stage: UUID, actor: Actor, tag: str) -> str:
                started = await production.stage_command(
                    actor, oid, stage, "start", key(), tag, uuid4()
                )
                completed = await production.stage_command(
                    actor, oid, stage, "complete", key(), started.tag, uuid4()
                )
                return completed.tag

            tag = await finish(a.id, winner, replay.tag)
            claimed = await production.stage_command(owner, oid, b.id, "claim", key(), tag, uuid4())
            tag = await finish(b.id, owner, claimed.tag)
            claimed = await production.stage_command(
                second, oid, c.id, "claim", key(), tag, uuid4()
            )
            tag = await finish(c.id, second, claimed.tag)
            changed = await production.stage_command(
                owner, oid, a.id, "rework", key(), tag, uuid4(), reason="Брак"
            )
            stages, _, _, tag = await production.list_stages(owner, oid, 1, 20)
            assert changed.tag == tag
            assert [(s.state, s.needs_review) for s in stages] == [
                ("ready", True),
                ("completed", False),
                ("pending", True),
            ]
            # Rework does not modify independent finished stage; re-accept and complete downstream.
            accepted = await production.stage_command(
                winner, oid, a.id, "accept", key(), tag, uuid4()
            )
            tag = await finish(a.id, winner, accepted.tag)
            accepted = await production.stage_command(
                second, oid, c.id, "accept", key(), tag, uuid4()
            )
            dated = await production.stage_command(
                owner,
                oid,
                c.id,
                "deadline.update",
                key(),
                accepted.tag,
                uuid4(),
                deadline_date=date(2035, 5, 21),
            )
            paused = await production.order_command(owner, oid, "pause", key(), dated.tag, uuid4())
            resumed = await production.order_command(
                owner, oid, "resume", key(), paused.etag, uuid4()
            )
            stages, _, _, tag = await production.list_stages(owner, oid, 1, 20)
            assert stages[2].deadline_date == date(2035, 5, 21)
            assert tag == resumed.etag
            tag = await finish(c.id, second, tag)
            complete = await production.order_command(owner, oid, "complete", key(), tag, uuid4())
            delivered = await production.order_command(
                owner, oid, "deliver", key(), complete.etag, uuid4()
            )
            corrected = await production.correction(
                owner, oid, "Коррекция", "Брак", key(), delivered.etag, uuid4()
            )
            assert (
                corrected.data["state"] == "draft"
                and corrected.data["number"] != delivered.data["number"]
            )
            original = await orders_service.get(owner, oid)
            assert original.data["state"] == "delivered"
            reopened = await production.order_command(
                owner,
                oid,
                "reopen",
                key(),
                original.etag,
                uuid4(),
                reason="Повторная обработка",
                stage_id=a.id,
            )
            assert reopened.data["state"] == "active"
            history = await orders_service.history(owner, oid, 1, 100)
            assert "order.deliver" in [event["action"] for event in history["data"]]
            assert any(
                event.get("relatedOrderId") == corrected.data["id"] for event in history["data"]
            )
            revoked = await orders_service.patch(
                owner,
                oid,
                key(),
                reopened.etag,
                OrderPatch(),
                uuid4(),
                verified_parties=[],
                membership_only=True,
            )
            with pytest.raises(ApiFailure) as denied:
                await production.stage_command(
                    second, oid, c.id, "claim", key(), revoked.etag, uuid4()
                )
            assert denied.value.status == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m3_http_contract_and_legacy_no_bypass(
    local_db: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml
    from test_contract import CONTRACT, validate_response

    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    monkeypatch.setitem(
        globals(),
        "PERMISSIONS",
        [
            "workflows.read",
            "workflows.write",
            "orders.read",
            "orders.internal.read",
            "orders.write",
            "orders.stages.manage",
            "orders.stages.assign",
            "orders.stages.execute",
            "orders.lifecycle.manage",
            "orders.defect.manage",
            "orders.history.read",
        ],
    )

    def headers(tag: str | None = None) -> dict[str, str]:
        result = request_headers(uuid4().hex)
        if tag:
            result["If-Match"] = tag
        return result

    with TestClient(
        create_app(tmp_path, run_outbox_worker=False, auth_transport=auth_transport())
    ) as client:
        draft = client.post("/api/v1/workflows", json=PAYLOAD, headers=headers())
        assert draft.status_code == 201
        validate_response(contract, "/api/v1/workflows", "post", 201, draft.json())
        w = draft.headers["Location"]
        edited = client.patch(w, json={"name": "Изменено"}, headers=headers(draft.headers["ETag"]))
        assert edited.status_code == 200
        publish = client.post(w + "/publish", headers=headers(edited.headers["ETag"]))
        assert publish.status_code == 201
        validate_response(contract, "/api/v1/workflows/{id}/publish", "post", 201, publish.json())
        assert client.get(publish.headers["Location"], headers=headers()).json() == publish.json()
        listing = client.get(w + "/versions", headers=headers())
        assert listing.status_code == 200
        validate_response(contract, "/api/v1/workflows/{id}/versions", "get", 200, listing.json())
        created = client.post(
            "/api/v1/orders", json={"title": "HTTP production"}, headers=headers()
        )
        assert created.status_code == 201
        o = created.headers["Location"]
        applied = client.put(
            o + "/workflow",
            json={"workflowId": draft.json()["id"], "versionId": publish.json()["id"]},
            headers=headers(created.headers["ETag"]),
        )
        assert applied.status_code == 200
        stage_list = client.get(o + "/stages", headers=headers())
        assert stage_list.status_code == 200
        validate_response(contract, "/api/v1/orders/{id}/stages", "get", 200, stage_list.json())
        s = stage_list.json()["data"][0]["id"]
        assert (
            client.post(
                o + "/stage", json={"stageId": s}, headers=headers(applied.headers["ETag"])
            ).status_code
            == 410
        )
        active = client.post(
            o + "/transitions", json={"action": "start"}, headers=headers(applied.headers["ETag"])
        )
        assert active.status_code == 200
        stage = o + "/stages/" + s
        claimed = client.post(
            stage + "/assignment/actions",
            json={"action": "claim"},
            headers=headers(active.headers["ETag"]),
        )
        assert claimed.status_code == 200
        validate_response(
            contract,
            "/api/v1/orders/{id}/stages/{stageId}/assignment/actions",
            "post",
            200,
            claimed.json(),
        )
        assert claimed.json()["accepted"]
        assert (
            client.post(
                stage + "/transitions",
                json={"action": "complete"},
                headers=headers(claimed.headers["ETag"]),
            ).status_code
            == 409
        )
        running = client.post(
            stage + "/transitions",
            json={"action": "start"},
            headers=headers(claimed.headers["ETag"]),
        )
        assert running.status_code == 200
        ended = client.post(
            stage + "/transitions",
            json={"action": "complete"},
            headers=headers(running.headers["ETag"]),
        )
        assert ended.status_code == 200
        validate_response(
            contract, "/api/v1/orders/{id}/stages/{stageId}/transitions", "post", 200, ended.json()
        )
        archived = client.post(w + "/archive", headers=headers(publish.headers["ETag"]))
        assert archived.status_code == 200
        assert client.get(publish.headers["Location"], headers=headers()).json() == publish.json()
        history = client.get(o + "/history", headers=headers())
        validate_response(contract, "/api/v1/orders/{id}/history", "get", 200, history.json())


def test_patch_preserves_invisible_characteristics(local_db: dict[str, str]) -> None:
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, FieldDefinition, OrderDraft, OrderPatch

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        actor = Actor(
            uuid4(), "employee", frozenset({"orders.read", "orders.internal.read", "orders.write"})
        )
        service = OrderService(engine, ZoneInfo("Europe/Moscow"))
        visible = FieldDefinition(name="Видимое", kind="text")
        hidden = FieldDefinition(name="Клиенту", kind="text", visible_to={"client"})
        try:
            created = await service.create(
                actor,
                uuid4().hex,
                OrderDraft(title="Скрытые поля"),
                uuid4(),
                definitions=[visible, hidden],
                values={visible.id: "old", hidden.id: "unchanged"},
            )
            oid = UUID(created.data["id"])
            assert len(created.data["characteristics"]) == 1
            changed = await service.patch(
                actor,
                oid,
                uuid4().hex,
                created.etag,
                OrderPatch(),
                uuid4(),
                definitions=[visible],
                values={visible.id: "new"},
                explicit_field_ids=frozenset({visible.id}),
            )
            assert changed.data["characteristics"][0]["value"] == "new"
            rows = await query(
                local_db, "SELECT id,value FROM da_core.order_fields WHERE order_id=$1", oid
            )
            assert {r["id"]: json.loads(r["value"]) for r in rows} == {
                visible.id: "new",
                hidden.id: "unchanged",
            }
            with pytest.raises(ApiFailure) as denied:
                await service.patch(
                    actor,
                    oid,
                    uuid4().hex,
                    changed.etag,
                    OrderPatch(),
                    uuid4(),
                    definitions=[hidden],
                    values={hidden.id: "oops"},
                    explicit_field_ids=frozenset({hidden.id}),
                )
            assert denied.value.status == 422
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_order_idempotency_replay_respects_current_field_visibility(local_db) -> None:
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, FieldDefinition, OrderDraft, OrderPatch

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        actor = Actor(
            uuid4(), "employee", frozenset({"orders.read", "orders.internal.read", "orders.write"})
        )
        service = OrderService(engine, ZoneInfo("Europe/Moscow"))
        field = FieldDefinition(name="Секрет после отзыва", kind="text")
        retained = FieldDefinition(name="Открыто", kind="text")
        draft = OrderDraft(title="Проверка повтора")
        key = uuid4().hex
        values = {field.id: "secret-old", retained.id: "public-old"}
        try:
            created = await service.create(
                actor, key, draft, uuid4(), definitions=[field, retained], values=values
            )
            oid = UUID(created.data["id"])
            patch_key = uuid4().hex
            updated = await service.patch(
                actor, oid, patch_key, created.etag, OrderPatch(title="Изменён"), uuid4()
            )
            changed_visibility = field.model_copy(update={"visible_to": {"client"}})
            await service.patch(
                actor,
                oid,
                uuid4().hex,
                updated.etag,
                OrderPatch(),
                uuid4(),
                definitions=[changed_visibility, retained],
                explicit_field_ids=frozenset({field.id, retained.id}),
            )
            for replay in (
                await service.create(
                    actor, key, draft, uuid4(), definitions=[field, retained], values=values
                ),
                await service.patch(
                    actor, oid, patch_key, created.etag, OrderPatch(title="Изменён"), uuid4()
                ),
            ):
                assert "secret-old" not in repr(replay.data)
                assert [v["definition"]["id"] for v in replay.data["characteristics"]] == [
                    str(retained.id)
                ]
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m5_discussion_visibility_history_and_draft_protection(local_db) -> None:
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from sqlalchemy import func, select

    from da_core.db import runtime_engine
    from da_core.discussions import CommentDraft, DiscussionService
    from da_core.errors import ApiFailure
    from da_core.material_models import comment_history, notification_outbox
    from da_core.materials_domain import DiscussionScope
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, VerifiedParty
    from da_core.partner_domain import PartnerTaskDraft
    from da_core.partner_service import PartnerTaskService

    employee = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.write",
                "orders.internal.read",
                "orders.delete",
                "orders.participants.manage",
                "comments.read",
                "comments.write",
                "comments.manage",
                "orders.partner_tasks.read",
                "orders.partner_tasks.manage",
            }
        ),
    )
    client = Actor(uuid4(), "client", frozenset({"orders.read", "comments.read", "comments.write"}))
    partner = Actor(uuid4(), "partner", client.permissions)
    other_partner = Actor(uuid4(), "partner", client.permissions)
    outsider = Actor(uuid4(), "client", client.permissions)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            orders = OrderService(engine, ZoneInfo("Europe/Moscow"))
            discussion = DiscussionService(engine, lambda: datetime.now(UTC))
            created = await orders.create(
                employee,
                "m5-discussion-create-00",
                OrderDraft(title="M5 discussion"),
                uuid4(),
                verified_parties=[
                    VerifiedParty(client.id, "client"),
                    VerifiedParty(partner.id, "partner"),
                    VerifiedParty(other_partner.id, "partner"),
                ],
            )
            order_id = UUID(created.data["id"])
            internal = await discussion.create(
                employee,
                order_id,
                CommentDraft(scope=DiscussionScope(audience="internal"), text="internal-only"),
                "m5-discussion-msg-001",
                uuid4(),
            )
            draft = CommentDraft(scope=DiscussionScope(audience="client"), text="customer-visible")
            visible = await discussion.create(
                employee, order_id, draft, "m5-discussion-msg-002", uuid4()
            )
            replay = await discussion.create(
                employee, order_id, draft, "m5-discussion-msg-002", uuid4()
            )
            assert replay == visible
            task_ids = {}
            for index, person in enumerate((partner, other_partner)):
                tasks = PartnerTaskService(engine, lambda: datetime.now(UTC), AsyncMock())
                task = await tasks.create(
                    employee,
                    order_id,
                    PartnerTaskDraft(partner_id=person.id, title="Fixture task"),
                    VerifiedParty(person.id, "partner"),
                    f"m6-fixture-task-{index}",
                    uuid4(),
                )
                task_ids[person.id] = task.id
                await discussion.create(
                    employee,
                    order_id,
                    CommentDraft(
                        scope=DiscussionScope(
                            audience="partner", partner_id=person.id, partner_task_id=task.id
                        ),
                        text=f"partner-only-{index}",
                    ),
                    f"m5-discussion-partner-{index}",
                    uuid4(),
                )
            partner_actor = Actor(
                partner.id, "partner", partner.permissions | {"orders.partner_tasks.read"}
            )
            own = await discussion.list_comments(
                partner_actor, order_id, 1, 100, partner_task_id=task_ids[partner.id]
            )
            assert own["totalItems"] == 1 and own["data"][0]["text"] == "partner-only-0"
            with pytest.raises(ApiFailure) as denied:
                await discussion.list_comments(
                    partner_actor, order_id, 1, 100, partner_task_id=task_ids[other_partner.id]
                )
            assert denied.value.status == 404
            listing = await discussion.list_comments(client, order_id, 1, 100)
            assert listing["totalItems"] == 1
            assert listing["data"][0]["id"] == str(visible.id)
            assert (await discussion.list_comments(employee, order_id, 1, 100))["totalItems"] == 4
            for actor, expected in ((partner, 403), (outsider, 404)):
                with pytest.raises(ApiFailure) as error:
                    await discussion.list_comments(actor, order_id, 1, 100)
                assert error.value.status == expected
            with pytest.raises(ApiFailure) as error:
                await discussion.mutate(
                    employee,
                    order_id,
                    internal.id,
                    "m5-discussion-edit-001",
                    '"stale"',
                    uuid4(),
                    text="changed",
                )
            assert error.value.status == 412
            edited = await discussion.mutate(
                employee,
                order_id,
                internal.id,
                "m5-discussion-edit-001",
                internal.tag,
                uuid4(),
                text="changed",
            )
            await discussion.mutate(
                employee,
                order_id,
                edited.id,
                "m5-discussion-delete-01",
                edited.tag,
                uuid4(),
                remove=True,
            )
            assert (await discussion.list_comments(employee, order_id, 1, 100))["totalItems"] == 3
            history = await discussion.history(employee, order_id, internal.id, 1, 100)
            assert history["totalItems"] == 3
            async with engine.connect() as conn:
                assert (
                    await conn.scalar(
                        select(func.count())
                        .select_from(comment_history)
                        .where(comment_history.c.comment_id == internal.id)
                    )
                    == 3
                )
                assert (
                    await conn.scalar(
                        select(func.count())
                        .select_from(notification_outbox)
                        .where(
                            notification_outbox.c.order_id == order_id,
                            notification_outbox.c.kind.like("comment.%"),
                        )
                    )
                    == 9
                )
            draft_order = await orders.create(
                employee, "m5-protected-draft-01", OrderDraft(title="M5 protected draft"), uuid4()
            )
            draft_id = UUID(draft_order.data["id"])
            await discussion.create(
                employee,
                draft_id,
                CommentDraft(scope=DiscussionScope(audience="internal"), text="retain history"),
                "m5-protected-comment",
                uuid4(),
            )
            with pytest.raises(ApiFailure) as error:
                await orders.lifecycle(
                    employee,
                    draft_id,
                    "m5-protected-delete-1",
                    draft_order.etag,
                    uuid4(),
                    remove=True,
                )
            assert error.value.status == 409
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m5_pin_unknown_reconcile_revocation_and_version_approval(local_db) -> None:
    from datetime import UTC, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.document_service import DocumentDraft, DocumentService, UnknownPinResult
    from da_core.errors import ApiFailure
    from da_core.materials_domain import DocumentIntent, DocumentVisibility, PinReceipt
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, VerifiedParty

    employee = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.write",
                "orders.internal.read",
                "orders.participants.manage",
                "orders.documents.read",
                "orders.documents.manage",
                "orders.documents.approve",
            }
        ),
    )
    client = Actor(
        uuid4(),
        "client",
        frozenset(
            {
                "orders.read",
                "orders.documents.read",
                "orders.documents.approve",
            }
        ),
    )
    stranger = Actor(uuid4(), "employee", employee.permissions)
    file_id, version1, version2 = uuid4(), uuid4(), uuid4()

    class StorageFixture:
        def __init__(self) -> None:
            self.receipts: dict[UUID, PinReceipt] = {}
            self.fail_after_pin = True
            self.calls = 0

        async def pin(self, intent: DocumentIntent, bearer: str) -> PinReceipt:
            assert bearer == "fixture-only-session"
            self.calls += 1
            receipt = self.receipts.setdefault(
                intent.id,
                PinReceipt(
                    link_id=intent.id,
                    file_id=intent.file_id,
                    version_id=intent.version_id,
                    size=5000,
                    sha256="a" * 64,
                    ready=True,
                    visibility="external",
                    name="fixture.pdf",
                ),
            )
            if self.fail_after_pin:
                raise UnknownPinResult()
            return receipt

        async def lookup_pin(self, intent: DocumentIntent) -> PinReceipt | None:
            return self.receipts.get(intent.id)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        storage = StorageFixture()
        current_identity = employee

        async def refresh(bearer: str) -> Actor:
            assert bearer == "fixture-only-session"
            return current_identity

        docs = DocumentService(engine, lambda: datetime.now(UTC), storage, refresh)
        try:
            orders = OrderService(engine, ZoneInfo("Europe/Moscow"))
            created = await orders.create(
                employee,
                "m5-document-order-001",
                OrderDraft(title="M5 storage fixtures"),
                uuid4(),
                verified_parties=[VerifiedParty(client.id, "client")],
            )
            order_id = UUID(created.data["id"])
            original = DocumentDraft(
                file_id=file_id,
                version_id=version1,
                category="working",
                visibility=DocumentVisibility(audiences={"internal", "client"}),
                required=True,
                approval_mode="both",
            )
            pending = await docs.attach(
                employee, order_id, original, "m5-document-pin-001", uuid4(), "fixture-only-session"
            )
            assert pending.intent.state == "pending"
            assert pending.intent.sha256 is None
            assert storage.calls == 1
            assert await docs.version_protected(file_id, version1)
            with pytest.raises(ApiFailure) as error:
                await docs.approve(
                    employee,
                    order_id,
                    pending.intent.id,
                    version1,
                    "approved",
                    None,
                    "m5-approve-pending-01",
                    pending.tag,
                    uuid4(),
                )
            assert error.value.status == 422
            current_identity = Actor(employee.id, employee.kind, frozenset())
            with pytest.raises(ApiFailure) as error:
                await docs.reconcile(
                    employee, order_id, pending.intent.id, uuid4(), "fixture-only-session"
                )
            assert error.value.status == 403
            assert await docs.version_protected(file_id, version1)
            current_identity = employee
            active = await docs.reconcile(
                employee, order_id, pending.intent.id, uuid4(), "fixture-only-session"
            )
            assert active.intent.state == "active"
            assert active.intent.sha256 == "a" * 64
            assert storage.calls == 1
            replay = await docs.attach(
                employee, order_id, original, "m5-document-pin-001", uuid4(), "fixture-only-session"
            )
            assert replay == active
            assert storage.calls == 1
            with pytest.raises(ApiFailure) as error:
                await docs.satisfied(stranger, order_id, active.intent.id)
            assert error.value.status == 404
            assert not await docs.satisfied(client, order_id, active.intent.id)
            staff_approval = await docs.approve(
                employee,
                order_id,
                active.intent.id,
                version1,
                "approved",
                None,
                "m5-staff-approve-001",
                active.tag,
                uuid4(),
            )
            assert not await docs.satisfied(client, order_id, active.intent.id)
            client_approval = await docs.approve(
                client,
                order_id,
                active.intent.id,
                version1,
                "approved",
                None,
                "m5-client-approve-01",
                staff_approval.tag,
                uuid4(),
            )
            assert await docs.satisfied(client, order_id, client_approval.intent.id)
            replacement = original.model_copy(
                update={
                    "version_id": version2,
                    "replaces_id": active.intent.id,
                    "replace_match": client_approval.tag,
                }
            )
            storage.fail_after_pin = False
            newer = await docs.attach(
                employee,
                order_id,
                replacement,
                "m5-document-replace-1",
                uuid4(),
                "fixture-only-session",
            )
            assert newer.intent.version_id == version2
            assert newer.intent.state == "active"
            assert not await docs.satisfied(client, order_id, newer.intent.id)
            assert await docs.version_protected(file_id, version1)
            assert await docs.version_protected(file_id, version2)
            with pytest.raises(ApiFailure) as error:
                await docs.approve(
                    client,
                    order_id,
                    newer.intent.id,
                    version1,
                    "approved",
                    None,
                    "m5-wrong-version-001",
                    newer.tag,
                    uuid4(),
                )
            assert error.value.status == 409
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m5_http_pin_receipt_scope_and_comments(local_db, monkeypatch, tmp_path) -> None:
    owner = str(uuid4())
    file_id, version_id = str(uuid4()), str(uuid4())
    perms = [
        "orders.read",
        "orders.internal.read",
        "orders.write",
        "orders.documents.read",
        "orders.documents.manage",
        "orders.documents.approve",
        "comments.read",
        "comments.write",
        "comments.manage",
        "files.read",
    ]
    monkeypatch.setenv("DA_FILES_URL", "http://files:8080")
    monkeypatch.setenv("DA_A_TO_B_TOKEN", "ci-scoped-ab")
    monkeypatch.setenv("DA_B_TO_A_TOKEN", "ci-scoped-ba")

    def d_response(request):
        assert request.headers["Authorization"] == "Bearer fixture-m5"
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": owner,
                        "enabled": True,
                        "kind": "employee",
                        "login": "fixture",
                        "displayName": "Fixture",
                        "roleIds": [],
                    },
                    "permissions": perms,
                },
            )
        assert request.url.path == "/internal/v1/auth/check"
        assert json.loads(request.content)["action"] in perms
        return httpx.Response(200, json={"allowed": True, "userId": owner})

    receipts = {}

    def b_response(request):
        assert request.headers["X-Service-Token"] == "ci-scoped-ab"
        link_id = request.url.path.split("/")[-1]
        if request.method == "PUT":
            assert request.headers["Authorization"] == "Bearer fixture-m5"
            receipts[link_id] = {
                "linkId": link_id,
                "fileId": file_id,
                "versionId": version_id,
                "size": 5000,
                "sha256": "a" * 64,
                "ready": True,
                "visibility": "external",
                "name": "fixture.pdf",
            }
            # Response lost after durable pin.
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(200, json=receipts[link_id])

    app = create_app(
        tmp_path,
        auth_transport=httpx.MockTransport(d_response),
        storage_transport=httpx.MockTransport(b_response),
        run_outbox_worker=False,
    )
    headers = {"Authorization": "Bearer fixture-m5"}

    def key():
        return {**headers, "Idempotency-Key": str(uuid4())}

    with TestClient(app) as client:
        order = client.post("/api/v1/orders", json={"title": "M5 HTTP fixture"}, headers=key())
        assert order.status_code == 201, order.text
        oid = order.json()["id"]
        root = f"/api/v1/orders/{oid}"
        doc = client.post(
            root + "/documents",
            json={
                "fileId": file_id,
                "versionId": version_id,
                "category": "working",
                "audiences": ["internal"],
                "approvalMode": "employee",
            },
            headers=key(),
        )
        assert doc.status_code == 202, doc.text
        published = doc.json()
        assert published["state"] == "pending" and published["name"] is None
        link_id = published["id"]
        protection = f"/internal/v1/files/{file_id}/versions/{version_id}/protection"
        assert client.get(protection, headers={"X-Service-Token": "ci-shared"}).status_code == 403
        assert client.get(protection, headers={"X-Service-Token": "ci-scoped-ba"}).json() == {
            "protected": True
        }
        pinned = client.post(root + f"/documents/{link_id}/reconcile", headers=headers)
        assert pinned.status_code == 200, pinned.text
        assert pinned.json()["name"] == "fixture.pdf"
        access = f"/internal/v1/orders/{oid}/files/{file_id}/versions/{version_id}/access/{owner}"
        assert client.post(
            access,
            json={"kind": "employee", "internalRead": True},
            headers={"X-Service-Token": "ci-scoped-ba"},
        ).json() == {"allowed": True}
        approval = client.post(
            root + f"/documents/{link_id}/approvals",
            json={"versionId": version_id, "decision": "approved"},
            headers={**key(), "If-Match": pinned.headers["etag"]},
        )
        assert approval.status_code == 200, approval.text
        assert client.get(root + f"/documents/{link_id}/approvals", headers=headers).json()[
            "satisfied"
        ]
        comment = client.post(
            root + "/comments",
            json={
                "text": "Fixture internal",
                "visibility": "internal",
                "attachmentLinkIds": [link_id],
            },
            headers=key(),
        )
        assert comment.status_code == 201, comment.text
        assert comment.json()["attachmentLinkIds"] == [link_id]
        assert client.get(root + "/comments", headers=headers).json()["totalItems"] == 1
        # A never hosts B pin creation.
        pin = f"/internal/v1/files/{file_id}/versions/{version_id}/pins/{link_id}"
        assert client.put(pin, headers=headers).status_code in (404, 405)


def test_m6_personal_preferences_recipient_dedup_and_current_scope(local_db) -> None:
    from datetime import UTC, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.discussions import CommentDraft, DiscussionService
    from da_core.errors import ApiFailure
    from da_core.materials_domain import DiscussionScope
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, VerifiedParty
    from da_core.workspace_domain import WorkspacePreferences
    from da_core.workspace_service import NotificationService, PreferencesService

    common = frozenset(
        {
            "orders.read",
            "comments.read",
            "comments.write",
            "notifications.read",
            "notifications.write",
            "workspace.preferences.read",
            "workspace.preferences.write",
        }
    )
    owner = Actor(
        uuid4(),
        "employee",
        common
        | {
            "orders.internal.read",
            "orders.write",
            "orders.participants.manage",
        },
    )
    recipient = Actor(uuid4(), "employee", common | {"orders.internal.read"})
    customer = Actor(uuid4(), "client", common)
    stranger = Actor(uuid4(), "employee", recipient.permissions)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:

            def clock():
                return datetime.now(UTC)

            prefs = PreferencesService(engine, clock)
            notices = NotificationService(engine, clock)
            comments = DiscussionService(engine, clock)
            orders = OrderService(engine, ZoneInfo("Europe/Moscow"))
            defaults = await prefs.get(owner)
            assert defaults.revision == 0
            custom = WorkspacePreferences(order=("history",), collapsed=("overview",))
            saved = await prefs.put(owner, custom, defaults.tag)
            assert saved.revision == 1
            assert (await prefs.get(owner)).data == custom
            assert (await prefs.get(recipient)).revision == 0
            with pytest.raises(ApiFailure) as error:
                await prefs.put(owner, WorkspacePreferences(), defaults.tag)
            assert error.value.status == 412
            with pytest.raises(ApiFailure) as error:
                await prefs.put(owner, WorkspacePreferences(), None)
            assert error.value.status == 428

            created = await orders.create(
                owner,
                "m6-notifications-order",
                OrderDraft(title="M6 fixture"),
                uuid4(),
                verified_parties=[
                    VerifiedParty(recipient.id, "employee"),
                    VerifiedParty(customer.id, "client"),
                ],
            )
            order_id = UUID(created.data["id"])
            msg = CommentDraft(scope=DiscussionScope(audience="client"), text="customer-notice")
            await comments.create(owner, order_id, msg, "m6-comment-event-001", uuid4())
            await comments.create(owner, order_id, msg, "m6-comment-event-001", uuid4())
            await comments.create(
                owner,
                order_id,
                CommentDraft(
                    scope=DiscussionScope(audience="internal"),
                    text="staff-only",
                ),
                "m6-comment-event-002",
                uuid4(),
            )
            # Other integration tests may share the disposable DB. Delivery is safely bounded.
            for _ in range(10):
                if not await notices.deliver():
                    break
            assert await notices.deliver() == 0
            visible = await notices.list_notifications(customer, 1, 100)
            assert visible["totalItems"] == 1
            assert visible["data"][0]["kind"] == "comment.create"
            assert "staff-only" not in repr(visible)
            staff_notices = await notices.list_notifications(recipient, 1, 100)
            assert staff_notices["totalItems"] == 3
            assert {e["kind"] for e in staff_notices["data"]} == {
                "comment.create",
                "order.assignment.update",
            }
            assert (await notices.list_notifications(stranger, 1, 100))["totalItems"] == 0
            unknown = UUID(visible["data"][0]["id"])
            with pytest.raises(ApiFailure) as error:
                await notices.mark_read(stranger, unknown, read=True)
            assert error.value.status == 404
            await notices.mark_read(customer, unknown, read=True)
            await notices.mark_read(customer, unknown, read=True)
            assert (await notices.list_notifications(customer, 1, 100, unread=True))[
                "totalItems"
            ] == 0
            await notices.mark_read(customer, unknown, read=False)
            assert (await notices.list_notifications(customer, 1, 100, unread=True))[
                "totalItems"
            ] == 1
            revoked = Actor(customer.id, customer.kind, common - {"comments.read"})
            assert (await notices.list_notifications(revoked, 1, 100))["totalItems"] == 0
            with pytest.raises(ApiFailure) as error:
                await notices.mark_read(revoked, unknown, read=True)
            assert error.value.status == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m6_partner_task_results_rework_and_revocation(local_db) -> None:
    from datetime import UTC, date, datetime
    from unittest.mock import AsyncMock
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from sqlalchemy import func, select

    from da_core.db import runtime_engine
    from da_core.document_service import DocumentService
    from da_core.errors import ApiFailure
    from da_core.materials_domain import PinReceipt
    from da_core.notification_events import emit_partner_overdue
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, VerifiedParty
    from da_core.partner_domain import PartnerTaskDraft
    from da_core.partner_models import partner_task_submissions
    from da_core.partner_service import PartnerTaskService

    staff = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "orders.read",
                "orders.internal.read",
                "orders.write",
                "orders.participants.manage",
                "orders.partner_tasks.read",
                "orders.partner_tasks.manage",
            }
        ),
    )
    perms = frozenset(
        {
            "orders.read",
            "orders.partner_tasks.read",
            "orders.partner_tasks.execute",
            "orders.documents.read",
            "files.read",
        }
    )
    partner = Actor(uuid4(), "partner", perms)
    outsider = Actor(uuid4(), "partner", perms)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        storage = AsyncMock()
        try:
            orders = OrderService(engine, ZoneInfo("Europe/Moscow"))
            tasks = PartnerTaskService(engine, lambda: datetime.now(UTC), storage)
            created = await orders.create(
                staff,
                "m6-partner-order-001",
                OrderDraft(title="M6 task"),
                uuid4(),
                verified_parties=[
                    VerifiedParty(partner.id, "partner"),
                    VerifiedParty(outsider.id, "partner"),
                ],
            )
            oid = UUID(created.data["id"])
            party = VerifiedParty(partner.id, "partner")
            draft = PartnerTaskDraft(partner_id=partner.id, title="Работа", requires_material=False)
            task = await tasks.create(staff, oid, draft, party, "m6-partner-create-01", uuid4())
            assert (await tasks.list_tasks(partner, None, 1, 20))["totalItems"] == 1
            assert (await tasks.list_tasks(outsider, None, 1, 20))["totalItems"] == 0
            with pytest.raises(ApiFailure) as denied:
                await tasks.get(outsider, oid, task.id)
            assert denied.value.status == 404
            accepted = await tasks.command(
                partner, oid, task.id, "accept", "m6-partner-accept-01", task.tag, uuid4()
            )
            with pytest.raises(ApiFailure) as error:
                await tasks.command(
                    partner, oid, task.id, "submit", "m6-partner-empty-001", accepted.tag, uuid4()
                )
            assert error.value.status == 409
            submitted = await tasks.command(
                partner,
                oid,
                task.id,
                "submit",
                "m6-partner-submit-01",
                accepted.tag,
                uuid4(),
                result_text="Первая сдача",
            )
            repeated = await tasks.command(
                partner,
                oid,
                task.id,
                "submit",
                "m6-partner-submit-01",
                accepted.tag,
                uuid4(),
                result_text="Первая сдача",
            )
            assert submitted == repeated
            rework = await tasks.command(
                staff,
                oid,
                task.id,
                "review.rework",
                "m6-partner-rework-01",
                submitted.tag,
                uuid4(),
                reason="Нужно уточнить",
            )
            again = await tasks.command(
                partner, oid, task.id, "accept", "m6-partner-accept-02", rework.tag, uuid4()
            )
            second = await tasks.command(
                partner,
                oid,
                task.id,
                "submit",
                "m6-partner-submit-02",
                again.tag,
                uuid4(),
                result_text="Вторая сдача",
            )
            async with engine.connect() as conn:
                count = await conn.scalar(
                    select(func.count())
                    .select_from(partner_task_submissions)
                    .where(partner_task_submissions.c.task_id == task.id)
                )
                assert count == 2
            assert storage.lookup_pin.await_count == 0  # text-only result needs no B.
            await tasks.command(
                staff,
                oid,
                task.id,
                "withdraw",
                "m6-partner-withdraw-1",
                second.tag,
                uuid4(),
                reason="Отзыв",
            )
            assert (await tasks.list_tasks(partner, None, 1, 20))["totalItems"] == 0
            with pytest.raises(ApiFailure) as denied:
                await tasks.get(partner, oid, task.id)
            assert denied.value.status == 404
            material = await tasks.create(
                staff,
                oid,
                PartnerTaskDraft(partner_id=partner.id, title="Материал", requires_material=True),
                party,
                "m6-partner-material-1",
                uuid4(),
            )
            started = await tasks.command(
                partner, oid, material.id, "accept", "m6-partner-material-2", material.tag, uuid4()
            )
            with pytest.raises(ApiFailure) as error:
                await tasks.command(
                    partner,
                    oid,
                    material.id,
                    "submit",
                    "m6-partner-material-3",
                    started.tag,
                    uuid4(),
                    result_text="Без файла",
                )
            assert error.value.status == 409

            started = await tasks.patch(
                staff,
                oid,
                material.id,
                {"deadline_date": date(2020, 1, 1)},
                "m6-partner-deadline",
                started.tag,
                uuid4(),
            )
            async with engine.begin() as conn:
                overdue = await emit_partner_overdue(
                    conn, oid, material.id, datetime.now(UTC), ZoneInfo("Europe/Moscow")
                )
                repeat = await emit_partner_overdue(
                    conn, oid, material.id, datetime.now(UTC), ZoneInfo("Europe/Moscow")
                )
                assert overdue is not None and repeat == overdue

            async def refresh(token):
                assert token == "fixture-partner"
                return partner

            async def pin(intent, token):
                assert token == "fixture-partner"
                receipt = PinReceipt(
                    link_id=intent.id,
                    file_id=intent.file_id,
                    version_id=intent.version_id,
                    size=5000,
                    sha256="b" * 64,
                    ready=True,
                    visibility="external",
                    name="result.pdf",
                )
                storage.lookup_pin.return_value = receipt
                return receipt

            storage.pin.side_effect = pin
            documents = DocumentService(
                engine, lambda: datetime.now(UTC), storage, refresh, material.id
            )
            pinned = await documents.attach_partner_result(
                partner, oid, uuid4(), uuid4(), "m6-partner-result-pin", uuid4(), "fixture-partner"
            )
            assert (
                pinned.intent.state == "active"
                and pinned.intent.visibility.partner_task_id == material.id
            )
            listing = await documents.list_links(partner, oid, 1, 20, None, material.id)
            assert listing["totalItems"] == 1
            with pytest.raises(ApiFailure) as denied:
                await documents.list_links(outsider, oid, 1, 20, None, material.id)
            assert denied.value.status == 404
            with pytest.raises(ApiFailure) as denied:
                await orders.get(partner, oid)
            assert denied.value.status == 404
            submitted_file = await tasks.command(
                partner,
                oid,
                material.id,
                "submit",
                "m6-partner-file-submit",
                started.tag,
                uuid4(),
                result_links=[pinned.intent.id],
            )
            assert submitted_file.state == "submitted"

        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m6_inquiry_before_order_ownership_clarification_and_link(local_db) -> None:
    from datetime import UTC, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from sqlalchemy import func, select

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.inquiry_domain import InquiryDraft
    from da_core.inquiry_models import inquiry_history
    from da_core.inquiry_service import InquiryService
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, VerifiedParty
    from da_core.workspace_service import NotificationService

    customer = Actor(
        uuid4(),
        "client",
        frozenset(
            {
                "inquiries.read",
                "inquiries.write",
                "orders.read",
                "notifications.read",
                "notifications.write",
            }
        ),
    )
    other = Actor(uuid4(), "client", customer.permissions)
    staff = Actor(
        uuid4(),
        "employee",
        frozenset(
            {
                "inquiries.read",
                "inquiries.triage",
                "notifications.read",
                "notifications.write",
                "orders.read",
                "orders.internal.read",
                "orders.write",
                "orders.participants.manage",
            }
        ),
    )
    other_staff = Actor(uuid4(), "employee", staff.permissions)

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            inquiries = InquiryService(engine, lambda: datetime.now(UTC))
            orders = OrderService(engine, ZoneInfo("Europe/Moscow"))
            draft = InquiryDraft(title="Печать", text="Нужен макет")
            item = await inquiries.create(customer, draft, "m6-inquiry-create-01", uuid4())
            assert item.state == "new" and not item.linked_order_id
            replay = await inquiries.create(customer, draft, "m6-inquiry-create-01", uuid4())
            assert replay == item
            assert (await inquiries.list(other, 1, 20))["totalItems"] == 0
            assert (await inquiries.list(staff, 1, 20))["totalItems"] >= 1
            accepted = await inquiries.command(
                staff, item.id, "accept", "m6-inquiry-accept-01", item.tag, uuid4()
            )
            with pytest.raises(ApiFailure) as denied:
                await inquiries.get(other_staff, item.id)
            assert denied.value.status == 404
            clarify = await inquiries.command(
                staff,
                item.id,
                "clarify",
                "m6-inquiry-clarify-1",
                accepted.tag,
                uuid4(),
                text="Уточните размер",
            )
            reply = await inquiries.command(
                customer, item.id, "reply", "m6-inquiry-reply-001", clarify.tag, uuid4(), text="А4"
            )
            assert reply.state == "accepted"
            wrong = await orders.create(
                staff,
                "m6-inquiry-wrong-order",
                OrderDraft(title="Чужой"),
                uuid4(),
                verified_parties=[VerifiedParty(other.id, "client")],
            )
            with pytest.raises(ApiFailure) as denied:
                await inquiries.command(
                    staff,
                    item.id,
                    "link",
                    "m6-inquiry-wrong-link",
                    reply.tag,
                    uuid4(),
                    order_id=UUID(wrong.data["id"]),
                )
            assert denied.value.status == 404
            right = await orders.create(
                staff,
                "m6-inquiry-right-order",
                OrderDraft(title="Верный"),
                uuid4(),
                verified_parties=[VerifiedParty(customer.id, "client")],
            )
            linked = await inquiries.command(
                staff,
                item.id,
                "link",
                "m6-inquiry-right-link",
                reply.tag,
                uuid4(),
                order_id=UUID(right.data["id"]),
            )
            assert linked.state == "linked"
            _, view = await inquiries.get(customer, item.id)
            assert view["linkedOrderId"] == right.data["id"]
            assert "customerId" not in view
            notices = NotificationService(engine, lambda: datetime.now(UTC))
            for _ in range(10):
                if not await notices.deliver():
                    break
            customer_events = await notices.list_notifications(customer, 1, 100)
            assert customer_events["totalItems"] == 3
            assert all(
                e["inquiryId"] == str(item.id) and e["orderId"] is None
                for e in customer_events["data"]
            )
            assert (await notices.list_notifications(staff, 1, 100))["totalItems"] == 1
            event = UUID(customer_events["data"][0]["id"])
            await notices.mark_read(customer, event, read=True)
            assert (await notices.list_notifications(customer, 1, 100, unread=True))[
                "totalItems"
            ] == 2
            revoked = Actor(customer.id, "client", customer.permissions - {"inquiries.read"})
            assert (await notices.list_notifications(revoked, 1, 100))["totalItems"] == 0

            async with engine.connect() as conn:
                count = await conn.scalar(
                    select(func.count())
                    .select_from(inquiry_history)
                    .where(inquiry_history.c.inquiry_id == item.id)
                )
                assert count == 5
            with pytest.raises(ApiFailure) as denied:
                await inquiries.get(other, item.id)
            assert denied.value.status == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_m6_http_roles_preferences_inquiry_and_partner_scope(local_db, tmp_path) -> None:
    import yaml
    from test_contract import CONTRACT, validate_response

    contract = yaml.safe_load(CONTRACT.read_text())
    ids = {name: str(uuid4()) for name in ("staff", "client", "other", "partner")}
    staff_permissions = [
        "orders.read",
        "orders.internal.read",
        "orders.write",
        "orders.participants.manage",
        "orders.partner_tasks.read",
        "orders.partner_tasks.manage",
        "inquiries.read",
        "inquiries.triage",
        "workspace.preferences.read",
        "workspace.preferences.write",
        "notifications.read",
        "notifications.write",
    ]
    roles = {
        "staff": ("employee", staff_permissions),
        "client": (
            "client",
            [
                "orders.read",
                "inquiries.read",
                "inquiries.write",
                "workspace.preferences.read",
                "workspace.preferences.write",
                "notifications.read",
                "notifications.write",
            ],
        ),
        "other": ("client", ["orders.read", "inquiries.read", "inquiries.write"]),
        "partner": (
            "partner",
            ["orders.read", "orders.partner_tasks.read", "orders.partner_tasks.execute"],
        ),
    }

    def d_response(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if request.url.path.startswith("/internal/v1/users/"):
            uid = request.url.path.split("/")[4]
            name = next(k for k, v in ids.items() if v == uid)
            return httpx.Response(200, json={"id": uid, "kind": roles[name][0], "enabled": True})
        kind, perms = roles[token]
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": ids[token],
                        "enabled": True,
                        "kind": kind,
                        "login": token,
                        "displayName": token,
                        "roleIds": [],
                    },
                    "permissions": perms,
                },
            )
        assert request.url.path == "/internal/v1/auth/check"
        return httpx.Response(
            200,
            json={"allowed": json.loads(request.content)["action"] in perms, "userId": ids[token]},
        )

    def headers(name, key=False, tag=None):
        value = {"Authorization": "Bearer " + name}
        if key:
            value["Idempotency-Key"] = str(uuid4())
        if tag:
            value["If-Match"] = tag
        return value

    with TestClient(
        create_app(
            tmp_path, auth_transport=httpx.MockTransport(d_response), run_outbox_worker=False
        )
    ) as client:
        for route in (
            "/api/v1/inquiries",
            "/api/v1/partner-tasks",
            "/api/v1/me/preferences",
            "/api/v1/me/notifications",
        ):
            assert client.get(route).status_code == 401
        pref = client.get("/api/v1/me/preferences", headers=headers("client"))
        assert pref.status_code == 200, pref.text
        validate_response(contract, "/api/v1/me/preferences", "get", 200, pref.json())
        updated = client.put(
            "/api/v1/me/preferences",
            json={"order": ["history"], "collapsed": [], "sidebarCollapsed": True},
            headers=headers("client", tag=pref.headers["etag"]),
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["data"]["sidebarCollapsed"] is True
        assert (
            client.get("/api/v1/me/preferences", headers=headers("staff")).json()["revision"] == 0
        )
        created = client.post(
            "/api/v1/inquiries",
            json={"title": "Fixture", "text": "Нужна печать"},
            headers=headers("client", True),
        )
        assert created.status_code == 201, created.text
        validate_response(contract, "/api/v1/inquiries", "post", 201, created.json())
        inquiry = created.json()["id"]
        assert (
            client.get(f"/api/v1/inquiries/{inquiry}", headers=headers("other")).status_code == 404
        )
        assert (
            client.post(
                f"/api/v1/inquiries/{inquiry}/actions",
                json={"action": "accept"},
                headers=headers("other", True, created.headers["etag"]),
            ).status_code
            == 403
        )
        accepted = client.post(
            f"/api/v1/inquiries/{inquiry}/actions",
            json={"action": "accept"},
            headers=headers("staff", True, created.headers["etag"]),
        )
        assert accepted.status_code == 200, accepted.text
        order = client.post(
            "/api/v1/orders",
            json={"title": "Partner fixture", "partnerIds": [ids["partner"]]},
            headers=headers("staff", True),
        )
        assert order.status_code == 201, order.text
        oid = order.json()["id"]
        assert client.get(f"/api/v1/orders/{oid}", headers=headers("partner")).status_code == 404
        path = f"/api/v1/orders/{oid}/partner-tasks"
        task = client.post(
            path,
            json={"title": "External task", "partnerId": ids["partner"], "requiresMaterial": False},
            headers=headers("staff", True),
        )
        assert task.status_code == 201, task.text
        validate_response(contract, "/api/v1/orders/{id}/partner-tasks", "post", 201, task.json())
        tid = task.json()["id"]
        own = client.get("/api/v1/partner-tasks", headers=headers("partner"))
        assert own.status_code == 200, own.text
        assert own.json()["totalItems"] == 1 and own.json()["data"][0]["id"] == tid
        assert "partnerId" not in own.json()["data"][0]
        assert client.get(f"/api/v1/orders/{oid}", headers=headers("partner")).status_code == 404
        accepted_task = client.post(
            path + f"/{tid}/actions",
            json={"action": "accept"},
            headers=headers("partner", True, task.headers["etag"]),
        )
        assert accepted_task.status_code == 200, accepted_task.text
        submit = client.post(
            path + f"/{tid}/actions",
            json={"action": "submit", "resultText": "Готово"},
            headers=headers("partner", True, accepted_task.headers["etag"]),
        )
        assert submit.status_code == 200, submit.text


def test_order_assignment_deadline_notifications_atomic_and_current_scope(local_db) -> None:
    from datetime import UTC, date, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.errors import ApiFailure
    from da_core.notification_events import emit_order_overdue
    from da_core.order_service import OrderService
    from da_core.orders_domain import Actor, OrderDraft, OrderPatch, VerifiedParty
    from da_core.workspace_service import NotificationService

    common = frozenset({"orders.read", "notifications.read", "notifications.write"})
    internal = common | {"orders.internal.read"}
    owner = Actor(uuid4(), "employee", internal | {"orders.write", "orders.participants.manage"})
    first = Actor(uuid4(), "employee", internal)
    second = Actor(uuid4(), "employee", internal)
    client = Actor(uuid4(), "client", common)
    stranger = Actor(uuid4(), "employee", internal)
    partner = Actor(uuid4(), "partner", internal | {"orders.partner_tasks.read"})
    zone = ZoneInfo("Europe/Moscow")

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        clock = datetime(2031, 1, 1, 10, tzinfo=UTC)
        service = OrderService(engine, zone, clock=lambda: clock)
        inbox = NotificationService(engine, lambda: datetime(2031, 1, 4, tzinfo=UTC))

        async def deliver() -> None:
            for _ in range(100):
                if not await inbox.deliver():
                    break

        async def kinds(actor: Actor) -> list[str]:
            return sorted(
                x["kind"] for x in (await inbox.list_notifications(actor, 1, 100))["data"]
            )

        try:
            parties = [
                VerifiedParty(first.id, "employee"),
                VerifiedParty(client.id, "client"),
                VerifiedParty(partner.id, "partner"),
            ]
            draft = OrderDraft(title="Срок и ответственный", deadline_date=date(2031, 1, 1))
            created = await service.create(
                owner, "notice-order-create-001", draft, uuid4(), verified_parties=parties
            )
            replay = await service.create(
                owner, "notice-order-create-001", draft, uuid4(), verified_parties=parties
            )
            assert replay.data["id"] == created.data["id"]
            oid = UUID(created.data["id"])
            await deliver()
            assert await kinds(first) == ["order.assignment.update"]
            assert await kinds(client) == []
            before = datetime(2031, 1, 1, 20, 59, tzinfo=UTC)
            after = datetime(2031, 1, 1, 21, 0, tzinfo=UTC)
            async with engine.begin() as conn:
                assert await emit_order_overdue(conn, oid, before, zone) is None
                assert await emit_order_overdue(conn, oid, after, zone) is not None
                assert await emit_order_overdue(conn, oid, after, zone) is not None
            await deliver()
            assert await kinds(first) == ["order.assignment.update", "order.overdue"]
            assert await kinds(client) == ["order.overdue"]
            replacement = [
                VerifiedParty(second.id, "employee"),
                VerifiedParty(client.id, "client"),
                VerifiedParty(partner.id, "partner"),
            ]
            patch = OrderPatch(deadline_date=date(2031, 1, 2))
            with pytest.raises(ApiFailure) as denied:
                await service.patch(
                    owner,
                    oid,
                    "notice-order-stale-001",
                    '"stale"',
                    patch,
                    uuid4(),
                    verified_parties=replacement,
                )
            assert denied.value.status == 412
            changed = await service.patch(
                owner,
                oid,
                "notice-order-change-001",
                created.etag,
                patch,
                uuid4(),
                verified_parties=replacement,
            )
            repeated = await service.patch(
                owner,
                oid,
                "notice-order-change-001",
                created.etag,
                patch,
                uuid4(),
                verified_parties=replacement,
            )
            assert changed.etag == repeated.etag
            await deliver()
            assert await kinds(first) == []  # revoked membership hides earlier messages
            assert await kinds(second) == ["order.assignment.update", "order.deadline.update"]
            assert await kinds(client) == ["order.deadline.update", "order.overdue"]
            assert await kinds(stranger) == []
            assert await kinds(partner) == []
            revoked = Actor(second.id, "employee", internal - {"orders.read"})
            assert await kinds(revoked) == []
            async with engine.begin() as conn:
                assert await emit_order_overdue(conn, oid, after, zone) is None
                next_due = datetime(2031, 1, 2, 21, tzinfo=UTC)
                await emit_order_overdue(conn, oid, next_due, zone)
                await emit_order_overdue(conn, oid, next_due, zone)
            await deliver()
            assert await kinds(second) == [
                "order.assignment.update",
                "order.deadline.update",
                "order.overdue",
            ]
            assert await kinds(client) == [
                "order.deadline.update",
                "order.overdue",
                "order.overdue",
            ]
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [403, 404, 409])
def test_definitive_first_pin_rejection_releases_intent(local_db, status) -> None:
    from datetime import UTC, datetime
    from uuid import UUID
    from zoneinfo import ZoneInfo

    from da_core.db import runtime_engine
    from da_core.document_service import DocumentDraft, DocumentService, UnknownPinResult
    from da_core.errors import ApiFailure
    from da_core.materials_domain import DocumentVisibility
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
                "orders.documents.read",
                "orders.documents.manage",
            }
        ),
    )

    class Storage:
        uncertain = False
        concurrent = False
        first_entered: asyncio.Event
        release_first: asyncio.Event

        async def pin(self, intent, bearer):
            self.link = intent.id
            if self.concurrent and not self.first_entered.is_set():
                self.first_entered.set()
                await self.release_first.wait()
                raise ApiFailure(status, "REJECTED", "fixture")
            if self.uncertain or self.concurrent:
                raise UnknownPinResult()
            raise ApiFailure(status, "REJECTED", "fixture")

        async def lookup_pin(self, intent):
            return None

    storage = Storage()

    async def refresh(bearer):
        return actor

    async def scenario() -> None:
        engine = runtime_engine()
        assert engine is not None
        try:
            docs = DocumentService(engine, lambda: datetime.now(UTC), storage, refresh)
            order = await OrderService(engine, ZoneInfo("Europe/Moscow")).create(
                actor, "fixture-create-rejection", OrderDraft(title="Rejected pin"), uuid4()
            )
            oid = UUID(order.data["id"])
            draft = DocumentDraft(
                file_id=uuid4(),
                version_id=uuid4(),
                category="working",
                visibility=DocumentVisibility(audiences={"internal"}),
            )
            key = "fixture-pin-rejected"
            with pytest.raises(ApiFailure) as error:
                await docs.attach(actor, oid, draft, key, uuid4(), "fixture")
            assert error.value.status == status
            assert not await docs.version_protected(draft.file_id, draft.version_id)
            rejected_id = storage.link
            storage.uncertain = True
            pending = await docs.attach(
                actor, oid, draft, "fixture-pin-retry-new", uuid4(), "fixture"
            )
            assert pending.intent.id != rejected_id
            assert pending.intent.state == "pending"
            storage.uncertain = False
            with pytest.raises(ApiFailure) as error:
                await docs.attach(actor, oid, draft, "fixture-pin-retry-new", uuid4(), "fixture")
            assert error.value.status == status
            still_pending = await docs.reconcile(actor, oid, pending.intent.id, uuid4(), "fixture")
            assert still_pending.intent.state == "pending"
            assert await docs.version_protected(draft.file_id, draft.version_id)

            # The first response arrives after a concurrent retry with an unknown result.
            # It must not lift protection for the potentially committed second request.
            second_draft = draft.model_copy(update={"version_id": uuid4()})
            storage.concurrent = True
            storage.first_entered = asyncio.Event()
            storage.release_first = asyncio.Event()
            concurrent_key = "fixture-concurrent-pin"
            first = asyncio.create_task(
                docs.attach(actor, oid, second_draft, concurrent_key, uuid4(), "fixture")
            )
            await asyncio.wait_for(storage.first_entered.wait(), timeout=5)
            try:
                second = await docs.attach(
                    actor, oid, second_draft, concurrent_key, uuid4(), "fixture"
                )
            finally:
                storage.release_first.set()
            with pytest.raises(ApiFailure):
                await first
            assert second.intent.state == "pending"
            assert await docs.version_protected(second_draft.file_id, second_draft.version_id)
        finally:
            await engine.dispose()

    asyncio.run(scenario())
