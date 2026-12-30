"""Production graphs and immutable version snapshots."""

from uuid import uuid4

import pytest

from da_core.errors import ApiFailure
from da_core.production_domain import ProductionGraph, StageSpec


def make_stages() -> list[StageSpec]:
    a, b, c, d = (uuid4() for _ in range(4))
    return [
        StageSpec(id=a, name="Подготовка", external_status="В работе", position=0),
        StageSpec(id=b, name="Печать", external_status="В работе", position=1, dependencies=(a,)),
        StageSpec(id=c, name="Независимый этап", external_status="В работе", position=2),
        StageSpec(id=d, name="Выдача", external_status="Готов", position=3, dependencies=(b, c)),
    ]


def test_graph_parallel_dependencies_and_descendants() -> None:
    a, b, c, d = make_stages()
    g = ProductionGraph((a, b, c, d))
    assert g.ready(set()) == {a.id, c.id}
    assert g.ready({a.id}) == {a.id, b.id, c.id}
    assert g.ready({a.id, b.id}) == {a.id, b.id, c.id}
    assert g.ready({a.id, b.id, c.id}) == {a.id, b.id, c.id, d.id}
    assert g.descendants(a.id) == {b.id, d.id}
    assert c.id not in g.descendants(a.id)


@pytest.mark.parametrize(
    "kind",
    ["missing", "self", "cycle", "duplicate_position", "duplicate_id", "duplicate_dependency"],
)
def test_graph_rejects_bad_structure(kind: str) -> None:
    a, b, c, d = make_stages()
    if kind == "missing":
        a = a.model_copy(update={"dependencies": (uuid4(),)})
    elif kind == "self":
        a = a.model_copy(update={"dependencies": (a.id,)})
    elif kind == "cycle":
        a = a.model_copy(update={"dependencies": (d.id,)})
    elif kind == "duplicate_position":
        b = b.model_copy(update={"position": a.position})
    elif kind == "duplicate_id":
        c = c.model_copy(update={"id": a.id})
    else:
        d = d.model_copy(update={"dependencies": (b.id, b.id)})
    with pytest.raises(ApiFailure) as error:
        ProductionGraph((a, b, c, d))
    assert error.value.status == 422


def test_graph_rejects_empty_and_unknown_stage() -> None:
    with pytest.raises(ApiFailure):
        ProductionGraph(())
    with pytest.raises(ApiFailure):
        ProductionGraph(tuple(make_stages())).descendants(uuid4())


def test_large_chain_does_not_depend_on_python_recursion_limit() -> None:
    ids = [uuid4() for _ in range(1200)]
    rows = tuple(
        StageSpec(
            id=i,
            name="Этап",
            external_status="В работе",
            position=n,
            dependencies=() if n == 0 else (ids[n - 1],),
        )
        for n, i in enumerate(ids)
    )
    graph = ProductionGraph(rows)
    assert graph.descendants(ids[0]) == set(ids[1:])


def test_snapshot_validates_graph_and_uses_publication_revision() -> None:
    from datetime import UTC, datetime

    from pydantic import ValidationError

    from da_core.production_domain import WorkflowVersion

    draft = make_stages()
    version = WorkflowVersion(
        id=uuid4(),
        workflow_id=uuid4(),
        version=1,
        draft_revision=3,
        name="Тест",
        published_at=datetime.now(UTC),
        published_by=uuid4(),
        stages=tuple(draft),
        field_definitions=(),
    )
    draft[0] = draft[0].model_copy(update={"name": "Изменено"})
    assert version.stages[0].name == "Подготовка"
    assert version.tag == f'"{version.workflow_id}:4"'
    with pytest.raises(ValidationError):
        version.name = "Изменено"
    with pytest.raises(ApiFailure):
        WorkflowVersion(
            id=uuid4(),
            workflow_id=uuid4(),
            version=2,
            draft_revision=4,
            name="Тест",
            published_at=datetime.now(UTC),
            published_by=uuid4(),
            stages=(),
            field_definitions=(),
        )


def test_order_fsm_lifecycle_and_reason() -> None:
    from da_core.production_domain import order_transition

    assert order_transition("draft", "start", has_version=True, fields_ready=True) == "active"
    assert order_transition("active", "pause") == "paused"
    assert order_transition("paused", "resume") == "active"
    assert order_transition("active", "complete", required_ready=True) == "completed"
    assert order_transition("completed", "deliver") == "delivered"
    assert order_transition("delivered", "reopen", reason="Брак", selected_stage=True) == "active"
    for state, action in [
        ("draft", "deliver"),
        ("active", "deliver"),
        ("paused", "complete"),
        ("delivered", "start"),
    ]:
        with pytest.raises(ApiFailure):
            order_transition(state, action)
    with pytest.raises(ApiFailure):
        order_transition("draft", "start")
    with pytest.raises(ApiFailure):
        order_transition("active", "complete")
    with pytest.raises(ApiFailure):
        order_transition("delivered", "reopen", selected_stage=True)


def test_stage_actions_require_accepted_owner_and_readiness() -> None:
    from da_core.production_domain import stage_transition

    assert (
        stage_transition("ready", "start", accepted_owner=True, dependencies_ready=True)
        == "in_progress"
    )
    assert (
        stage_transition(
            "in_progress",
            "complete",
            accepted_owner=True,
            dependencies_ready=True,
            conditions_ready=True,
        )
        == "completed"
    )
    assert stage_transition("ready", "skip", required=False, reason="Не нужно") == "skipped"
    assert stage_transition("completed", "rework", reason="Брак") == "ready"
    for params in [
        {"accepted_owner": False, "dependencies_ready": True},
        {"accepted_owner": True, "dependencies_ready": False},
    ]:
        with pytest.raises(ApiFailure):
            stage_transition("ready", "start", **params)
    with pytest.raises(ApiFailure):
        stage_transition("in_progress", "complete", accepted_owner=True, dependencies_ready=True)
    with pytest.raises(ApiFailure):
        stage_transition("ready", "skip", reason="Не нужно")


def test_claim_decision_only_unassigned_ready_employee() -> None:
    from da_core.production_domain import claim_stage

    actor = uuid4()
    assert claim_stage("ready", actor, None, dependencies_ready=True) == actor
    for stage, assignee, deps in [
        ("pending", None, True),
        ("ready", uuid4(), True),
        ("ready", None, False),
    ]:
        with pytest.raises(ApiFailure):
            claim_stage(stage, actor, assignee, dependencies_ready=deps)


def test_history_projection_excludes_raw_characteristics() -> None:
    from da_core.order_service import history_details

    before = {"state": "draft", "deadline_date": "2035-05-01", "values": {"private": "INTERNAL"}}
    after = {"state": "active", "deadline_date": "2035-05-02", "values": {"private": "NOT VISIBLE"}}
    assert history_details(before, after) == {
        "changes": {
            "state": {"before": "draft", "after": "active"},
            "deadlineDate": {"before": "2035-05-01", "after": "2035-05-02"},
        }
    }


def test_m3_stage_history_contains_assignment_and_deadline_changes() -> None:
    from da_core.order_service import history_details

    stage_id = str(uuid4())
    assignee = str(uuid4())
    before = [
        {
            "id": stage_id,
            "name": "Печать",
            "state": "ready",
            "accepted": False,
            "assignee_id": None,
            "deadline_date": None,
        }
    ]
    after = {
        "stageId": stage_id,
        "after": [
            {
                "id": stage_id,
                "name": "Печать",
                "state": "in_progress",
                "accepted": True,
                "assignee_id": assignee,
                "deadline_date": "2035-05-02",
            }
        ],
    }
    projected = history_details(before, after)
    assert projected["stageChanges"][0]["changes"]["assigneeId"] == {
        "before": None,
        "after": assignee,
    }
    assert projected["stageChanges"][0]["changes"]["deadlineDate"] == {
        "before": None,
        "after": "2035-05-02",
    }
