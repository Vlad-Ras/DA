"""Public A admission limits, independently of PostgreSQL or real D."""

from collections import Counter
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient

from da_core.app import create_app
from da_core.rate_limit import RequestLimiter


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_cold_burst_allows_ten_users_without_shared_nat_penalty() -> None:
    limiter = RequestLimiter(clock=Clock())
    actors = [uuid4() for _ in range(10)]
    for _ in range(10):
        for actor in actors:
            assert limiter.global_request() is None
            assert limiter.actor_request(actor) is None
    assert limiter.global_request() == 1


def test_actor_limits_are_independent_bounded_and_recover() -> None:
    clock = Clock()
    limiter = RequestLimiter(clock=clock, actor_rate=2, actor_burst=2, max_actors=3)
    actor = uuid4()
    assert limiter.actor_request(actor) is None
    assert limiter.actor_request(actor) is None
    assert limiter.actor_request(actor) == 1
    assert limiter.actor_request(uuid4()) is None
    clock.now += 0.5
    assert limiter.actor_request(actor) is None
    assert limiter.actor_request(actor) == 1
    for _ in range(100):
        assert limiter.actor_request(uuid4()) is None
    assert limiter.actor_count == 3


def test_global_429_before_d_and_no_limit_on_service_health_or_files(tmp_path) -> None:
    clock = Clock()
    limiter = RequestLimiter(clock=clock, global_rate=2, global_burst=2)
    calls = Counter()

    def d_response(request: httpx.Request):
        calls[request.url.path] += 1
        return httpx.Response(401)

    # No auth transport call for the missing Authorization header.
    with TestClient(
        create_app(
            tmp_path,
            auth_transport=httpx.MockTransport(d_response),
            rate_limiter=limiter,
            run_outbox_worker=False,
        )
    ) as client:
        for i in range(2):
            assert (
                client.get("/api/v1/orders", headers={"X-Forwarded-For": str(i)}).status_code == 401
            )
        result = client.get(
            "/api/v1/orders",
            headers={"Authorization": "Bearer attacker", "X-Forwarded-For": "spoofed"},
        )
        assert result.status_code == 429
        assert result.json()["code"] == "RATE_LIMITED"
        assert UUID(result.json()["requestId"])
        assert result.headers["x-request-id"] == result.json()["requestId"]
        assert result.headers["retry-after"] == "1"
        assert result.headers["cache-control"] == "no-store"
        import yaml
        from jsonschema import Draft7Validator
        from test_contract import CONTRACT, resolve

        contract = yaml.safe_load(CONTRACT.read_text())
        response = resolve(contract, contract["paths"]["/api/v1/orders"]["get"]["responses"]["429"])
        Draft7Validator(
            response["content"]["application/json"]["schema"],
            format_checker=Draft7Validator.FORMAT_CHECKER,
        ).validate(result.json())
        Draft7Validator(response["headers"]["Retry-After"]["schema"]).validate(
            int(result.headers["retry-after"])
        )
        assert not calls
        # These routes never consume the public A admission bucket.
        assert client.get("/live").status_code == 200
        assert client.get("/health").status_code == 503
        assert client.get("/api/v1/files").status_code == 404
        assert client.get("/api/v1/auth/me").status_code == 404
        assert client.get("/internal/v1/auth/check").status_code == 404
        clock.now += 0.5
        assert client.get("/api/v1/orders").status_code == 401


def test_verified_identity_shares_quota_across_bearers_not_headers(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_A_TO_D_TOKEN", "test-a-to-d")
    other, actor = uuid4(), uuid4()
    calls = Counter()
    clock = Clock()
    limiter = RequestLimiter(clock=clock, global_burst=20, actor_rate=1, actor_burst=1)

    def d_response(request: httpx.Request):
        bearer = request.headers.get("Authorization")
        uid = other if bearer == "Bearer other" else actor
        calls[request.url.path] += 1
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": str(uid),
                        "login": "fixture",
                        "displayName": "Fixture",
                        "enabled": True,
                        "kind": "employee",
                        "roleIds": [],
                    },
                    "permissions": ["orders.read"],
                },
            )
        if request.url.path == "/internal/v1/auth/check":
            return httpx.Response(200, json={"allowed": True, "userId": str(uid)})
        raise AssertionError(request.url.path)

    with TestClient(
        create_app(
            tmp_path,
            auth_transport=httpx.MockTransport(d_response),
            rate_limiter=limiter,
            run_outbox_worker=False,
        )
    ) as client:
        # Database absent: first authorized request passes limiter and gets genuine 503.
        first = client.get("/api/v1/orders", headers={"Authorization": "Bearer session-one"})
        assert first.status_code == 503
        second = client.get(
            "/api/v1/orders",
            headers={
                "Authorization": "Bearer session-two",
                "X-Forwarded-For": "different",
                "X-User-ID": str(other),
            },
        )
        assert second.status_code == 429
        assert second.headers["retry-after"] == "1"
        assert second.json()["code"] == "RATE_LIMITED"
        assert calls["/internal/v1/auth/check"] == 1  # actor quota before second D check
        assert (
            client.get("/api/v1/orders", headers={"Authorization": "Bearer other"}).status_code
            == 503
        )
        clock.now += 1
        assert (
            client.get(
                "/api/v1/orders", headers={"Authorization": "Bearer session-one"}
            ).status_code
            == 503
        )


def test_ten_concurrent_clients_same_network_admitted(tmp_path, monkeypatch) -> None:
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_A_TO_D_TOKEN", "test-a-to-d")
    limiter = RequestLimiter(clock=Clock())
    actors = {f"Bearer actor-{index}": uuid4() for index in range(10)}

    def d_response(request: httpx.Request):
        uid = actors[request.headers["Authorization"]]
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": str(uid),
                        "login": "fixture",
                        "displayName": "Fixture",
                        "enabled": True,
                        "kind": "employee",
                        "roleIds": [],
                    },
                    "permissions": ["orders.read"],
                },
            )
        if request.url.path == "/internal/v1/auth/check":
            return httpx.Response(200, json={"allowed": True, "userId": str(uid)})
        raise AssertionError(request.url.path)

    with TestClient(
        create_app(
            tmp_path,
            auth_transport=httpx.MockTransport(d_response),
            rate_limiter=limiter,
            run_outbox_worker=False,
        )
    ) as client:

        def read_orders(bearer: str) -> list[int]:
            return [
                client.get(
                    "/api/v1/orders",
                    headers={"Authorization": bearer, "X-Forwarded-For": "192.0.2.1"},
                ).status_code
                for _ in range(10)
            ]

        with ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(read_orders, actors))
        # No real DB: all accepted requests reach normal DB_UNAVAILABLE.
        assert outcomes == [[503] * 10] * 10
        assert limiter.actor_count == 10
        assert client.get("/api/v1/orders").status_code == 429


def test_multiple_permission_checks_charge_one_public_request(monkeypatch) -> None:
    import asyncio

    from starlette.requests import Request

    from da_core.auth import AuthClient

    monkeypatch.setenv("DA_AUTH_URL", "http://admin-security:8080")
    monkeypatch.setenv("DA_A_TO_D_TOKEN", "test-a-to-d")
    uid = uuid4()
    limiter = RequestLimiter(clock=Clock(), actor_burst=1)

    def d_response(request: httpx.Request):
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(
                200,
                json={
                    "user": {
                        "id": str(uid),
                        "login": "fixture",
                        "displayName": "Fixture",
                        "enabled": True,
                        "kind": "employee",
                        "roleIds": [],
                    },
                    "permissions": ["orders.read", "orders.write"],
                },
            )
        return httpx.Response(200, json={"allowed": True, "userId": str(uid)})

    async def verify() -> None:
        auth = AuthClient(httpx.MockTransport(d_response), limiter=limiter)
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/orders",
                "headers": [(b"authorization", b"Bearer fixture")],
            }
        )
        assert (await auth.actor(request, "orders.read", "order")).id == uid
        assert (await auth.actor(request, "orders.write", "order")).id == uid
        assert limiter.actor_request(uid) == 1

    asyncio.run(verify())


def test_rate_limit_scope_matches_shared_contract() -> None:
    import yaml
    from test_contract import CONTRACT

    from da_core.rate_limit import is_public_a_path

    contract = yaml.safe_load(CONTRACT.read_text())
    for path, methods in contract["paths"].items():
        tags = {
            tag
            for operation in methods.values()
            if isinstance(operation, dict)
            for tag in operation.get("tags", [])
        }
        if "A" in tags and path.startswith("/api/v1/"):
            assert is_public_a_path(path), path
        elif path.startswith("/internal/") or tags.intersection({"B", "D"}):
            assert not is_public_a_path(path), path
