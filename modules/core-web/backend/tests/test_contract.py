import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft7Validator

from da_core.app import create_app

configured = os.getenv("DA_CONTRACT_PATH")
CONTRACT = (
    Path(configured)
    if configured
    else Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
)


@pytest.fixture(scope="session")
def contract() -> dict[str, Any]:
    with CONTRACT.open(encoding="utf-8") as file:
        return yaml.safe_load(file)


def resolve(doc: dict[str, Any], value: Any) -> Any:
    if isinstance(value, dict):
        if "$ref" in value:
            target: Any = doc
            for part in value["$ref"][2:].split("/"):
                target = target[part.replace("~1", "/").replace("~0", "~")]
            return resolve(doc, target)
        result = {k: resolve(doc, v) for k, v in value.items() if k != "nullable"}
        if value.get("nullable") is True:
            return {"anyOf": [result, {"type": "null"}]}
        return result
    if isinstance(value, list):
        return [resolve(doc, v) for v in value]
    return value


def validate_response(doc: dict[str, Any], path: str, method: str, status: int, data: Any) -> None:
    schema = doc["paths"][path][method]["responses"][str(status)]["content"]["application/json"][
        "schema"
    ]
    Draft7Validator(resolve(doc, schema), format_checker=Draft7Validator.FORMAT_CHECKER).validate(
        data
    )


def test_order_route_contract_and_scoped_service_identity(
    contract: dict[str, Any], tmp_path: Path
) -> None:
    assert contract["info"]["version"] == "0.5.0"
    # In-process schema only: production docs and OpenAPI URLs stay disabled.
    routes = {
        (path, method)
        for path, methods in create_app(tmp_path).openapi()["paths"].items()
        for method in methods
    }
    required = {
        "/api/v1/orders": {"get", "post"},
        "/api/v1/orders/{id}": {"get", "patch", "delete"},
        "/api/v1/orders/{id}/copy": {"post"},
        "/api/v1/orders/{id}/archive": {"post"},
        "/api/v1/orders/{id}/participants": {"get", "put"},
        "/api/v1/orders/{id}/history": {"get"},
        "/api/v1/orders/numbering-settings": {"get", "patch"},
        "/api/v1/workflows/{id}/field-definitions": {"get", "put"},
        "/api/v1/workflows": {"get", "post"},
        "/api/v1/workflows/{id}": {"get", "patch"},
        "/api/v1/workflows/{id}/archive": {"post"},
        "/api/v1/workflows/{id}/publish": {"post"},
        "/api/v1/workflows/{id}/versions": {"get"},
        "/api/v1/workflows/{id}/versions/{versionId}": {"get"},
        "/api/v1/orders/{id}/workflow": {"put"},
        "/api/v1/orders/{id}/stages": {"get", "put"},
        "/api/v1/orders/{id}/stage": {"post"},
        "/api/v1/orders/{id}/transitions": {"post"},
        "/api/v1/orders/{id}/stages/{stageId}/transitions": {"post"},
        "/api/v1/orders/{id}/stages/{stageId}/assignment": {"put"},
        "/api/v1/orders/{id}/stages/{stageId}/assignment/actions": {"post"},
        "/api/v1/orders/{id}/stages/{stageId}/deadline": {"patch"},
        "/api/v1/orders/{id}/corrections": {"post"},
        "/internal/v1/orders/{id}/access/{userId}": {"get"},
        "/api/v1/partner-tasks": {"get"},
        "/api/v1/orders/{id}/partner-tasks": {"get", "post"},
        "/api/v1/orders/{id}/partner-tasks/{taskId}": {"get", "patch"},
        "/api/v1/orders/{id}/partner-tasks/{taskId}/actions": {"post"},
        "/api/v1/orders/{id}/partner-tasks/{taskId}/history": {"get"},
        "/api/v1/orders/{id}/partner-tasks/{taskId}/results": {"post"},
        "/api/v1/orders/{id}/partner-tasks/{taskId}/results/{linkId}/reconcile": {"post"},
        "/api/v1/inquiries": {"get", "post"},
        "/api/v1/inquiries/{id}": {"get"},
        "/api/v1/inquiries/{id}/actions": {"post"},
        "/api/v1/inquiries/{id}/history": {"get"},
        "/api/v1/me/preferences": {"get", "put"},
        "/api/v1/me/notifications": {"get"},
        "/api/v1/me/notifications/{eventId}": {"patch"},
        "/api/v1/orders/{id}/documents": {"get", "post"},
        "/api/v1/orders/{id}/documents/{linkId}": {"patch", "delete"},
        "/api/v1/orders/{id}/documents/{linkId}/versions": {"post"},
        "/api/v1/orders/{id}/documents/{linkId}/reconcile": {"post"},
        "/api/v1/orders/{id}/documents/{linkId}/approvals": {"get", "post"},
        "/api/v1/orders/{id}/comments": {"get", "post"},
        "/api/v1/orders/{id}/comments/{commentId}": {"patch", "delete"},
        "/api/v1/orders/{id}/comments/{commentId}/history": {"get"},
        "/internal/v1/files/{fileId}/versions/{versionId}/protection": {"get"},
        "/internal/v1/orders/{id}/files/{fileId}/versions/{versionId}/access/{userId}": {"post"},
    }
    for path, methods in required.items():
        for method in methods:
            assert (path, method) in routes and method in contract["paths"][path]
    assert ("/internal/v1/audit/events", "post") not in routes
    assert ("/internal/v1/users/{id}/identity", "get") not in routes
    pin = "/internal/v1/files/{fileId}/versions/{versionId}/pins/{linkId}"
    assert (pin, "put") not in routes  # B owns physical pin.
    assert contract["paths"][pin]["put"]["security"] == [
        {"aFilesServiceAuth": [], "bearerAuth": []}
    ]
    assert contract["paths"]["/internal/v1/files/{fileId}/versions/{versionId}/protection"]["get"][
        "security"
    ] == [{"bCoreServiceAuth": []}]

    assert contract["paths"]["/internal/v1/audit/events"]["post"]["security"] == [
        {"aServiceAuth": []}
    ]
    assert contract["paths"]["/internal/v1/orders/{id}/access/{userId}"]["get"]["security"] == [
        {"dServiceAuth": []}
    ]
    for name in ("AuditInput", "DeferredUserAuditInput"):
        assert {"document", "partner_task", "inquiry"} <= set(
            contract["components"]["schemas"][name]["properties"]["objectType"]["enum"]
        )
    assert "partnerTaskId" in contract["components"]["schemas"]["PinInput"]["properties"]
    assert "number" not in contract["components"]["schemas"]["OrderInput"]["properties"]
    assert "number" not in contract["components"]["schemas"]["OrderPatch"]["properties"]


def test_order_projections_match_actual_contract(contract: dict[str, Any]) -> None:
    from datetime import UTC, date, datetime
    from uuid import uuid4

    from da_core.order_service import OrderSnapshot, Party, project
    from da_core.orders_domain import Actor, FieldDefinition

    owner = Actor(uuid4(), "employee", frozenset({"orders.read", "orders.internal.read"}))
    external = Actor(uuid4(), "client", frozenset({"orders.read", "orders.internal.read"}))
    field = FieldDefinition(name="Тираж", kind="integer", visible_to={"internal", "client"})
    private = FieldDefinition(name="Внутреннее", kind="text")
    snapshot = OrderSnapshot(
        id=uuid4(),
        number="DA-2030-000001",
        title="Test",
        description="Internal",
        source="Source",
        state="draft",
        created_by=owner.id,
        deadline_at=None,
        deadline_date=date(2030, 1, 1),
        archived_at=None,
        deleted_at=None,
        revision=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        parties=[Party(user_id=external.id, kind="client")],
        definitions=[field, private],
        values={field.id: 3, private.id: "Secret"},
    )
    for actor in (owner, external):
        view = project(actor, snapshot).data
        validate_response(contract, "/api/v1/orders/{id}", "get", 200, view)
        validate_response(contract, "/api/v1/orders", "post", 201, view)
        validate_response(
            contract,
            "/api/v1/orders",
            "get",
            200,
            {"data": [view], "totalItems": 1, "page": 1, "pageSize": 20},
        )
