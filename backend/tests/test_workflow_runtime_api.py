from uuid import uuid4
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event

from app.core.security import create_access_token, get_password_hash
from app.db.session import SessionLocal, engine
from app.models.bug import Bug
from app.models.iteration import Iteration
from app.models.notification import Notification
from app.models.project_member import ProjectMember
from app.models.relation import ObjectRelation
from app.models.requirement import Requirement
from app.models.work_item_iteration_history import WorkItemIterationHistory
from app.models.role import RoleCapability
from app.models.test_run import TestRun as RunModel
from app.models.user import User
from app.models.workflow_definition import WorkflowState, WorkflowTransition, WorkflowTransitionRole
from app.services import iteration_service, workflow_runtime_service
from app.services.exception_center_service import _state_requires_owner_from_context
from app.views.workflow_runtime_view import (
    WorkflowTransitionActionRead,
    WorkflowTransitionBatchItem,
    WorkflowTransitionBatchRequest,
)


@pytest.fixture(autouse=True)
def _real_iteration_defaults(client: TestClient):
    client.enable_real_iteration_defaults()


def test_transition_item_loader_requests_a_database_row_lock():
    class QuerySpy:
        def __init__(self):
            self.locked = False
            self.populated_existing = False
            self.item = object()

        def filter(self, *args):
            return self

        def with_for_update(self):
            self.locked = True
            return self

        def populate_existing(self):
            self.populated_existing = True
            return self

        def first(self):
            return self.item

    class SessionSpy:
        def __init__(self):
            self.query_spy = QuerySpy()

        def query(self, model):
            return self.query_spy

    db = SessionSpy()

    item = workflow_runtime_service._get_item_for_transition(db, "bug", 1)

    assert item is db.query_spy.item
    assert db.query_spy.locked is True
    assert db.query_spy.populated_existing is True


def test_execute_transition_uses_ordered_execution_item_loader(monkeypatch):
    class LockObserved(Exception):
        pass

    monkeypatch.setattr(workflow_runtime_service, "ensure_default_workflow_templates", lambda db: None)
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_execution",
        lambda *args: (_ for _ in ()).throw(LockObserved()),
    )

    with pytest.raises(LockObserved):
        workflow_runtime_service.execute_transition(
            object(),
            "bug",
            1,
            SimpleNamespace(transition_id=1),
            SimpleNamespace(id=1),
        )


def test_bug_activation_locks_iterations_before_reloading_bug(monkeypatch):
    events = []
    preview = SimpleNamespace(iteration_id=9)
    reloaded = SimpleNamespace(iteration_id=9)

    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item",
        lambda *args: events.append("preview") or preview,
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_activation_target_iteration_id",
        lambda *args: 3,
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "lock_iterations_for_mutation",
        lambda db, ids: events.append(("iterations", tuple(sorted(ids))))
        or {iteration_id: SimpleNamespace(id=iteration_id) for iteration_id in ids if iteration_id is not None},
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_transition",
        lambda *args: events.append("item") or reloaded,
    )

    result = workflow_runtime_service._get_item_for_execution(
        object(),
        "bug",
        1,
        SimpleNamespace(transition_id=7, payload={"target_iteration_id": 3}),
    )

    assert result is reloaded
    assert events == ["preview", ("iterations", (3, 9)), "item"]


def test_transition_membership_change_rolls_back_and_retries_lock_order(monkeypatch):
    events = []
    previews = iter([SimpleNamespace(iteration_id=9), SimpleNamespace(iteration_id=5)])
    reloads = iter([SimpleNamespace(iteration_id=5), SimpleNamespace(iteration_id=5)])

    class SessionSpy:
        def rollback(self):
            events.append("rollback")

    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item",
        lambda *args: events.append("preview") or next(previews),
    )
    monkeypatch.setattr(workflow_runtime_service, "_activation_target_iteration_id", lambda *args: None)
    monkeypatch.setattr(
        workflow_runtime_service,
        "lock_iterations_for_mutation",
        lambda db, ids: events.append(("iterations", tuple(sorted(i for i in ids if i is not None))))
        or {iteration_id: SimpleNamespace(id=iteration_id) for iteration_id in ids if iteration_id is not None},
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_transition",
        lambda *args: events.append("item") or next(reloads),
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "ensure_default_workflow_templates",
        lambda db: events.append("templates"),
    )

    item = workflow_runtime_service._get_item_for_execution(
        SessionSpy(),
        "bug",
        1,
        SimpleNamespace(transition_id=7, payload={}),
    )

    assert item.iteration_id == 5
    assert events == [
        "preview", ("iterations", (9,)), "item", "rollback", "templates",
        "preview", ("iterations", (5,)), "item",
    ]


def test_persistent_transition_membership_change_returns_stable_conflict(monkeypatch):
    rollbacks = []

    class SessionSpy:
        def rollback(self):
            rollbacks.append(True)

    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item",
        lambda *args: SimpleNamespace(iteration_id=9),
    )
    monkeypatch.setattr(workflow_runtime_service, "_activation_target_iteration_id", lambda *args: None)
    monkeypatch.setattr(
        workflow_runtime_service,
        "lock_iterations_for_mutation",
        lambda db, ids: {9: SimpleNamespace(id=9)},
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_transition",
        lambda *args: SimpleNamespace(iteration_id=5),
    )
    monkeypatch.setattr(workflow_runtime_service, "ensure_default_workflow_templates", lambda db: None)

    with pytest.raises(HTTPException) as exc_info:
        workflow_runtime_service._get_item_for_execution(
            SessionSpy(),
            "bug",
            1,
            SimpleNamespace(transition_id=7, payload={}),
        )

    error = exc_info.value
    assert error.status_code == 409
    assert error.detail["code"] == "ITERATION_STATE_CONFLICT"
    assert len(rollbacks) == 3


def test_iteration_mutation_locks_are_acquired_in_id_order(monkeypatch):
    locked_ids = []
    monkeypatch.setattr(
        iteration_service,
        "_get_active_iteration",
        lambda db, iteration_id, for_update: locked_ids.append(iteration_id) or SimpleNamespace(id=iteration_id),
    )

    iteration_service.lock_iterations_for_mutation(object(), {9, None, 3})

    assert locked_ids == [3, 9]


def test_iteration_transition_locks_its_item_directly_once(monkeypatch):
    calls = []
    iteration = SimpleNamespace(id=4)
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item",
        lambda *args: pytest.fail("iteration transition performed an unlocked preview"),
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "lock_iterations_for_mutation",
        lambda *args: pytest.fail("iteration transition locked its row twice"),
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_transition",
        lambda *args: calls.append("item") or iteration,
    )

    result = workflow_runtime_service._get_item_for_execution(
        object(),
        "iteration",
        4,
        SimpleNamespace(transition_id=1, payload={}),
    )

    assert result is iteration
    assert calls == ["item"]


def test_list_available_transitions_uses_nonlocking_item_loader(monkeypatch):
    item = object()
    monkeypatch.setattr(workflow_runtime_service, "ensure_default_workflow_templates", lambda db: None)
    monkeypatch.setattr(workflow_runtime_service, "_get_item", lambda *args: item)
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item_for_transition",
        lambda *args: pytest.fail("list_available_transitions acquired a row lock"),
    )
    monkeypatch.setattr(workflow_runtime_service, "_resolve_definition_context", lambda *args: None)

    assert workflow_runtime_service.list_available_transitions(object(), "bug", 1, None) == []


def test_batch_available_transitions_prepares_default_templates_once(monkeypatch):
    template_preparations = []
    monkeypatch.setattr(
        workflow_runtime_service,
        "ensure_default_workflow_templates",
        lambda db: template_preparations.append(db),
    )
    monkeypatch.setattr(
        workflow_runtime_service,
        "_get_item",
        lambda db, object_type, object_id: SimpleNamespace(id=object_id),
    )
    monkeypatch.setattr(workflow_runtime_service, "_resolve_definition_context", lambda *args: None)
    db = object()

    result = workflow_runtime_service.batch_available_transitions(
        db,
        WorkflowTransitionBatchRequest(
            items=[
                WorkflowTransitionBatchItem(object_type="project", id=11),
                WorkflowTransitionBatchItem(object_type="project", id=12),
            ]
        ),
        SimpleNamespace(id=7),
    )

    assert [item.id for item in result.items] == [11, 12]
    assert template_preparations == [db]


def test_batch_available_transitions_has_bounded_query_growth(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Batch query project {uuid4().hex[:8]}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement_ids = []
    for index in range(8):
        response = client.post(
            "/api/v1/requirements",
            json={"project_id": project_id, "title": f"Batch query requirement {index}"},
        )
        assert response.status_code == 200, response.text
        requirement_ids.append(response.json()["id"])

    query_count = 0

    def count_query(*_args, **_kwargs):
        nonlocal query_count
        query_count += 1

    db = SessionLocal()
    event.listen(engine, "before_cursor_execute", count_query)
    try:
        actor = db.query(User).filter(User.username == "shuwan.yang", User.deleted == 0).first()

        def measured_count(ids):
            nonlocal query_count
            query_count = 0
            workflow_runtime_service.batch_available_transitions(
                db,
                WorkflowTransitionBatchRequest(
                    items=[WorkflowTransitionBatchItem(object_type="requirement", id=item_id) for item_id in ids]
                ),
                actor,
            )
            return query_count

        single_count = measured_count(requirement_ids[:1])
        batch_count = measured_count(requirement_ids)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)
        db.close()

    assert batch_count <= single_count + 20


def test_batch_available_transitions_has_bounded_query_growth_for_project_member(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Member batch project {uuid4().hex[:8]}"}).json()
    member_id, _token = _create_user("Batch member")
    _add_project_member(project["id"], member_id, "developer")
    requirement_ids = [
        client.post(
            "/api/v1/requirements",
            json={"project_id": project["id"], "title": f"Member batch requirement {index}"},
        ).json()["id"]
        for index in range(8)
    ]
    query_count = 0

    def count_query(*_args, **_kwargs):
        nonlocal query_count
        query_count += 1

    db = SessionLocal()
    event.listen(engine, "before_cursor_execute", count_query)
    try:
        actor = db.query(User).filter(User.id == member_id).one()

        def measured_count(ids):
            nonlocal query_count
            query_count = 0
            workflow_runtime_service.batch_available_transitions(
                db,
                WorkflowTransitionBatchRequest(
                    items=[WorkflowTransitionBatchItem(object_type="requirement", id=item_id) for item_id in ids]
                ),
                actor,
            )
            return query_count

        single_count = measured_count(requirement_ids[:1])
        batch_count = measured_count(requirement_ids)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)
        db.close()

    assert batch_count <= single_count + 5


def test_batch_available_transitions_preserves_all_project_member_roles(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Multi-role batch project {uuid4().hex[:8]}"}).json()
    member_id, _token = _create_user("Multi-role batch member")
    _add_project_member(project["id"], member_id, "developer")
    _add_project_member(project["id"], member_id, "project_owner")
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project["id"], "title": "Multi-role batch requirement"},
    ).json()
    request = WorkflowTransitionBatchRequest(
        items=[WorkflowTransitionBatchItem(object_type="requirement", id=requirement["id"])]
    )

    db = SessionLocal()
    try:
        actor = db.query(User).filter(User.id == member_id).one()
        expected = [
            action.model_dump()
            for action in workflow_runtime_service.list_available_transitions(
                db, "requirement", requirement["id"], actor
            )
        ]
        with workflow_runtime_service.workflow_runtime_batch_cache(db):
            workflow_runtime_service._prime_batch_available_transitions(db, request, actor)
            cached_role_ids = workflow_runtime_service.project_member_role_ids(db, project["id"], actor.id)
        batch = workflow_runtime_service.batch_available_transitions(db, request, actor)
    finally:
        db.close()

    assert cached_role_ids == set(_role_ids_for_capabilities("developer", "project_owner"))
    assert [action.model_dump() for action in batch.items[0].transitions] == expected


def test_batch_available_transitions_has_bounded_query_growth_for_iterations(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Iteration batch project {uuid4().hex[:8]}"}).json()
    owner_id, _token = _create_user("Iteration batch owner")
    _add_project_member(project["id"], owner_id, "project_owner")
    iteration_ids = [
        client.post(
            "/api/v1/iterations",
            json={"project_ids": [project["id"]], "name": f"Batch iteration {index} {uuid4().hex[:6]}"},
        ).json()["id"]
        for index in range(8)
    ]
    query_count = 0

    def count_query(*_args, **_kwargs):
        nonlocal query_count
        query_count += 1

    db = SessionLocal()
    event.listen(engine, "before_cursor_execute", count_query)
    try:
        actor = db.query(User).filter(User.id == owner_id).one()

        def measured_count(ids):
            nonlocal query_count
            query_count = 0
            workflow_runtime_service.batch_available_transitions(
                db,
                WorkflowTransitionBatchRequest(
                    items=[WorkflowTransitionBatchItem(object_type="iteration", id=item_id) for item_id in ids]
                ),
                actor,
            )
            return query_count

        single_count = measured_count(iteration_ids[:1])
        batch_count = measured_count(iteration_ids)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)
        db.close()

    assert batch_count <= single_count + 20


def test_batch_available_transitions_matches_single_results_for_core_types(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Batch parity project {uuid4().hex[:8]}"}).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project["id"], "title": "Batch parity requirement"},
    ).json()
    task = client.post(
        "/api/v1/tasks",
        json={"project_id": project["id"], "title": "Batch parity task", "task_type": "standalone_operation"},
    ).json()
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project["id"], "title": "Batch parity bug"},
    ).json()
    refs = [
        ("project", project["id"]),
        ("requirement", requirement["id"]),
        ("task", task["id"]),
        ("bug", bug["id"]),
    ]
    db = SessionLocal()
    try:
        actor = db.query(User).filter(User.username == "shuwan.yang", User.deleted == 0).first()
        singles = {
            ref: [action.model_dump() for action in workflow_runtime_service.list_available_transitions(db, *ref, actor)]
            for ref in refs
        }
        batch = workflow_runtime_service.batch_available_transitions(
            db,
            WorkflowTransitionBatchRequest(
                items=[WorkflowTransitionBatchItem(object_type=object_type, id=object_id) for object_type, object_id in refs]
            ),
            actor,
        )
    finally:
        db.close()

    assert {
        (item.object_type, item.id): [action.model_dump() for action in item.transitions]
        for item in batch.items
    } == singles


def test_workflow_transition_action_response_preserves_action_key():
    action = WorkflowTransitionActionRead(
        transition_id=1,
        action_key="approve_review",
        action_name="评审通过",
        from_state_id=2,
        to_state_id=3,
    )

    assert action.model_dump()["action_key"] == "approve_review"


def test_ownerless_visibility_only_requires_handler_for_current_handler_scope():
    item = SimpleNamespace(owner_id=None)
    role_authorized_transition = SimpleNamespace(
        ui_config={"requires_owner": True, "handler_scope": "allowed_identity"}
    )
    current_handler_transition = SimpleNamespace(
        ui_config={"requires_owner": True, "handler_scope": "current_handler"}
    )

    assert workflow_runtime_service._matches_ownerless_visibility(
        "requirement", item, role_authorized_transition
    ) is True
    assert workflow_runtime_service._matches_ownerless_visibility(
        "requirement", item, current_handler_transition
    ) is False

    context = SimpleNamespace(
        transitions=[
            SimpleNamespace(
                definition_id=1,
                from_state_id=2,
                ui_config=role_authorized_transition.ui_config,
                condition_config=None,
            )
        ]
    )
    workflow_item = SimpleNamespace(workflow_definition_id=1, current_state_id=2)
    assert _state_requires_owner_from_context(context, workflow_item) is False

    context.transitions[0].ui_config = current_handler_transition.ui_config
    assert _state_requires_owner_from_context(context, workflow_item) is True


def _create_user(full_name: str, role_key: str | None = None) -> tuple[int, str]:
    db = SessionLocal()
    try:
        user = User(
            username=f"runtime_{uuid4().hex[:8]}",
            full_name=full_name,
            password_hash=get_password_hash("User123456"),
            is_active=True,
            is_system_admin=role_key == "system_admin",
        )
        db.add(user)
        db.flush()
        db.commit()
        return user.id, create_access_token(user.username)
    finally:
        db.close()


def _state_role(state_id: int) -> str | None:
    with SessionLocal() as db:
        return db.query(WorkflowState.state_role).filter(WorkflowState.id == state_id).scalar()


def _add_project_member(project_id: int, user_id: int, project_role: str, sort_order: int = 0) -> None:
    db = SessionLocal()
    try:
        role_id = _role_id_for_capability(db, project_role)
        db.add(
            ProjectMember(
                project_id=project_id,
                user_id=user_id,
                role_id=role_id,
                sort_order=sort_order,
                is_workbench_participant=True,
            )
        )
        db.commit()
    finally:
        db.close()


def _create_system_template_scheme(client: TestClient, name: str, **role_fields) -> dict:
    response = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": name,
            "creation_mode": "template",
            "template_source": {"source_type": "system", "source_id": "system-standard"},
            **_role_id_fields(role_fields),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _role_id_for_capability(db, capability: str) -> int:
    normalized = {"product_owner": "product_manager", "project_member": "viewer"}.get(capability, capability)
    role_id = db.query(RoleCapability.role_id).filter(RoleCapability.capability == normalized).scalar()
    assert role_id is not None, f"Missing role capability: {normalized}"
    return int(role_id)


def _role_ids_for_capabilities(*capabilities: str) -> list[int]:
    with SessionLocal() as db:
        return [_role_id_for_capability(db, capability) for capability in capabilities]


def _role_id_fields(fields: dict) -> dict:
    result = dict(fields)
    for legacy_name, value in list(result.items()):
        if not legacy_name.endswith("_roles"):
            continue
        prefix = legacy_name.removesuffix("_roles")
        capabilities = [item.strip() for item in str(value or "").split(",") if item.strip()]
        result.pop(legacy_name)
        result[f"{prefix}_role_ids"] = _role_ids_for_capabilities(*capabilities)
    return result


def _scheme_definition(client: TestClient, config_id: int, object_type: str) -> dict:
    definitions = client.get(
        f"/api/v1/workflow-definitions?scope_type=assignee_rule_config&scope_id={config_id}"
    ).json()
    return next(item for item in definitions if item["object_type"] == object_type)


def _enable_scheme(client: TestClient, config_id: int) -> None:
    response = client.post(f"/api/v1/assignee-rule-configs/{config_id}/enable")
    assert response.status_code == 200, response.text


def _project_iteration_id(client: TestClient, project_id: int) -> int:
    page = client.get(f"/api/v1/projects/{project_id}/iterations").json()
    if page["items"]:
        return page["items"][0]["id"]
    created = client.post(
        "/api/v1/iterations",
        json={"project_ids": [project_id], "name": f"Runtime Iteration {uuid4().hex[:8]}"},
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _start_iteration(client: TestClient, iteration_id: int) -> dict:
    response = client.post(
        f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
        json={"action_key": "start", "delegate_reason": "N-002 iteration state setup"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_runtime_discovers_executes_and_audits_transitions_by_state_id(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"ID Runtime Project {uuid4().hex[:8]}"}).json()
    user_id, token = _create_user("ID Runtime Member", "project_member")
    _add_project_member(project["id"], user_id, "project_member")
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project["id"], "iteration_id": _project_iteration_id(client, project["id"]), "title": "ID runtime requirement"},
        headers={"Authorization": f"Bearer {token}"},
    ).json()

    actions = client.get(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transitions",
        headers={"Authorization": f"Bearer {token}", "X-Test-Raw-Transition-Request": "1"},
    )

    assert actions.status_code == 200
    claim = next(item for item in actions.json() if item["action_name"] == "认领")
    assert isinstance(claim["transition_id"], int)
    assert claim["action_key"] == "claim"
    assert "list_priority" not in claim
    assert claim["sort_order"] >= 0
    assert claim["from_state_id"] == requirement["current_state_id"]
    assert claim["to_state_id"] != claim["from_state_id"]

    executed = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"transition_id": claim["transition_id"]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert executed.status_code == 200, executed.text
    assert executed.json()["current_state_id"] == claim["to_state_id"]
    assert _state_role(executed.json()["current_state_id"]) == "waiting_iteration"
    assert executed.json()["state_category"] == "normal"
    loaded = client.get(f"/api/v1/requirements/{requirement['id']}").json()
    assert loaded["current_state_id"] == claim["to_state_id"]
    assert _state_role(loaded["current_state_id"]) == "waiting_iteration"

    history = client.get(f"/api/v1/requirements/{requirement['id']}/status-operations").json()
    operation = history[-1]
    assert operation["workflow_definition_id"] == requirement["workflow_definition_id"]
    assert operation["from_state_id"] == claim["from_state_id"]
    assert operation["to_state_id"] == claim["to_state_id"]
    assert operation["from_state_name"] == "待分派"
    assert _state_role(operation["to_state_id"]) == "waiting_iteration"

    rejected_legacy = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "claim"},
        headers={"Authorization": f"Bearer {token}", "X-Test-Raw-Transition-Request": "1"},
    )
    assert rejected_legacy.status_code == 422


def _create_project_with_bug_workflow(client: TestClient) -> tuple[int, int]:
    _create_user("Runtime Developer Role Seed", "developer")
    config = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": f"Runtime Config {uuid4().hex[:8]}",
                "requirement_owner_role_ids": [],
                "task_owner_role_ids": [],
                "test_case_tester_role_ids": _role_ids_for_capabilities("tester"),
                "test_run_owner_role_ids": _role_ids_for_capabilities("tester"),
                "bug_owner_role_ids": [],
            "creation_mode": "template",
            "template_source": {"source_type": "system", "source_id": "system-standard"},
        },
    )
    assert config.status_code == 201
    definitions = client.get(
        f"/api/v1/workflow-definitions?scope_type=assignee_rule_config&scope_id={config.json()['id']}"
    ).json()
    definition = next(item for item in definitions if item["object_type"] == "bug")
    graph = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
                "initial_state_id": -1,
                "states": [
                    {"id": -1, "status_name": "Pending", "category": "start", "state_role": "unassigned", "x": 100, "y": 100},
                    {"id": -2, "status_name": "Fixing", "category": "normal", "state_role": "active_work", "x": 300, "y": 100},
                    {"id": -4, "status_name": "Waiting", "category": "normal", "state_role": "waiting_iteration", "x": 200, "y": 180},
                {"id": -3, "status_name": "Closed", "category": "terminal", "terminal_kind": "completed", "x": 500, "y": 100},
            ],
            "transitions": [
                {
                        "action_key": "start_fixing",
                        "action_name": "确认",
                        "from_state_id": -2,
                        "to_state_id": -2,
                    "handler_rule": {
                        "target_type": "project_role",
                        "fallback_type": "keep_current",
                    },
                    "handler_target_role_ids": _role_ids_for_capabilities("developer"),
                    "ui_config": {
                        "button_type": "success",
                        "list_display": "primary",
                        "list_priority": 10,
                    },
                },
                {
                        "action_key": "close",
                        "action_name": "关闭",
                        "from_state_id": -2,
                        "to_state_id": -3,
                    "handler_rule": {"target_type": "keep_current", "fallback_type": "keep_current"},
                    "ui_config": {
                        "button_type": "danger",
                        "list_display": "more",
                        "list_priority": 100,
                        "confirm_required": True,
                    },
                    "form_config": {
                        "title": "关闭 Bug",
                        "fields": [{"field": "reason", "label": "关闭原因", "type": "text", "required": True}],
                    },
                },
            ],
        },
    )
    assert graph.status_code == 200, graph.text
    enabled = client.post(f"/api/v1/assignee-rule-configs/{config.json()['id']}/enable")
    assert enabled.status_code == 200, enabled.text
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Runtime Project {uuid4().hex[:8]}", "assignee_rule_config_id": config.json()["id"]},
    )
    assert project.status_code == 200
    return config.json()["id"], project.json()["id"]


def _create_project_with_requirement_workflow(client: TestClient) -> tuple[int, int]:
    config = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": f"Runtime Requirement Config {uuid4().hex[:8]}",
                "requirement_owner_role_ids": [],
                "task_owner_role_ids": [],
                "test_case_tester_role_ids": _role_ids_for_capabilities("tester"),
                "test_run_owner_role_ids": _role_ids_for_capabilities("tester"),
                "bug_owner_role_ids": [],
            "creation_mode": "template",
            "template_source": {"source_type": "system", "source_id": "system-standard"},
        },
    )
    assert config.status_code == 201
    definitions = client.get(
        f"/api/v1/workflow-definitions?scope_type=assignee_rule_config&scope_id={config.json()['id']}"
    ).json()
    definition = next(item for item in definitions if item["object_type"] == "requirement")
    graph = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {
                    "id": -1,
                    "status_name": "Pending Assignment",
                    "category": "start",
                    "state_role": "unassigned",
                    "x": 100,
                    "y": 100,
                },
                {
                    "id": -2,
                    "status_name": "Waiting Iteration",
                    "category": "normal",
                    "state_role": "waiting_iteration",
                    "x": 300,
                    "y": 100,
                },
                {
                    "id": -3,
                    "status_name": "Processing",
                    "category": "normal",
                    "state_role": "active_work",
                    "x": 500,
                    "y": 100,
                },
            ],
            "transitions": [
                {
                    "action_key": "claim",
                    "action_name": "认领",
                    "from_state_id": -1,
                    "to_state_id": -2,
                    "allowed_roles": "project_member",
                    "handler_rule": {"target_type": "actor", "fallback_type": "keep_current"},
                },
                {
                    "action_key": "start_iteration",
                    "action_name": "Start Iteration",
                    "from_state_id": -2,
                    "to_state_id": -3,
                    "handler_rule": {"target_type": "keep_current", "fallback_type": "keep_current"},
                },
                {
                    "action_key": "defer",
                    "action_name": "延期",
                    "from_state_id": -3,
                    "to_state_id": -1,
                    "handler_rule": {"target_type": "keep_current", "fallback_type": "keep_current"},
                    "form_config": {
                        "fields": [
                            {"field": "target_iteration_id", "label": "目标迭代", "type": "number", "required": False},
                            {"field": "remark", "label": "备注", "type": "textarea", "required": False},
                        ]
                    },
                }
            ],
        },
    )
    assert graph.status_code == 200
    enabled = client.post(f"/api/v1/assignee-rule-configs/{config.json()['id']}/enable")
    assert enabled.status_code == 200, enabled.text
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Runtime Requirement Project {uuid4().hex[:8]}", "assignee_rule_config_id": config.json()["id"]},
    )
    assert project.status_code == 200
    return config.json()["id"], project.json()["id"]


def test_runtime_lists_configured_transitions_and_batch(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, _ = _create_user("Runtime Listed Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Runtime Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    )
    assert bug.status_code == 200, bug.text
    bug = bug.json()

    listed = client.get(f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions")
    batch = client.post(
        "/api/v1/workflow-runtime/transitions/batch",
        json={"items": [{"object_type": "bug", "id": bug["id"]}]},
    )

    assert listed.status_code == 200
    assert [item["action_key"] for item in listed.json()] == ["start_fixing", "close"]
    assert listed.json()[0]["list_display"] == "primary"
    assert listed.json()[1]["form_config"]["title"] == "关闭 Bug"
    assert batch.status_code == 200
    assert batch.json()["items"][0]["transitions"][0]["action_name"] == "确认"


def test_runtime_exposes_manual_owner_flag_from_handler_rule(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, _ = _create_user("Runtime Manual Flag Owner", "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Manual Owner Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    db = SessionLocal()
    try:
        from app.models.workflow_definition import WorkflowTransition

        transition = (
            db.query(WorkflowTransition)
            .filter(WorkflowTransition.action_key == "start_fixing")
            .order_by(WorkflowTransition.id.desc())
            .first()
        )
        transition.handler_rule = {**(transition.handler_rule or {}), "allow_manual_owner": True}
        db.commit()
    finally:
        db.close()

    listed = client.get(f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions")

    assert listed.status_code == 200
    assert listed.json()[0]["form_config"]["allow_manual_owner"] is True


def test_runtime_executes_notification_trigger_and_post_action_with_audit_result(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, token = _create_user("Runtime Automation Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Automation Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    db = SessionLocal()
    try:
        transition = db.query(WorkflowTransition).filter(WorkflowTransition.action_key == "start_fixing").order_by(WorkflowTransition.id.desc()).first()
        transition.trigger_config = {
            "type": "notification",
            "receiver": "actor",
            "title": "Workflow started",
        }
        transition.post_action_config = {
            "type": "notification",
            "receiver": "next_handler",
            "title": "Work item assigned",
        }
        db.commit()
    finally:
        db.close()

    executed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing"},
        headers={"Authorization": f"Bearer {token}"},
    )
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()

    assert executed.status_code == 200
    assert [item["stage"] for item in history[-1]["selected_values"]["automation_results"]] == ["trigger", "post_action"]
    db = SessionLocal()
    try:
        titles = {
            item.title
            for item in db.query(Notification).filter(
                Notification.object_type == "bug",
                Notification.object_id == bug["id"],
            ).all()
        }
    finally:
        db.close()
    assert {"Workflow started", "Work item assigned"} <= titles


def test_runtime_rejects_unsupported_historical_component_without_mutation(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, token = _create_user("Runtime Invalid Config Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Invalid Config Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    db = SessionLocal()
    try:
        transition = db.query(WorkflowTransition).filter(WorkflowTransition.action_key == "start_fixing").order_by(WorkflowTransition.id.desc()).first()
        transition.trigger_config = {"type": "legacy_script"}
        db.commit()
    finally:
        db.close()

    executed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert executed.status_code == 422
    assert client.get(f"/api/v1/bugs/{bug['id']}").json()["current_state_id"] == bug["current_state_id"]


def test_runtime_executes_transition_and_assigns_next_handler(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    developer_id, developer_token = _create_user("Runtime Developer", "developer")
    _add_project_member(project_id, developer_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Execute Bug {uuid4().hex[:8]}", "owner_id": developer_id},
    ).json()

    executed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing", "payload": {"remark": "take it"}},
        headers={"Authorization": f"Bearer {developer_token}"},
    )

    assert executed.status_code == 200
    assert executed.json()["status_name"] == "Fixing"
    assert executed.json()["owner_id"] == developer_id
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    assert history[-1]["action"] == "start_fixing"
    assert history[-1]["actor_name"] == "Runtime Developer"


def test_runtime_manager_delegate_requires_reason_and_records_snapshot(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    developer_id, _ = _create_user("Original Developer", "developer")
    manager_id, manager_token = _create_user("Runtime Manager", "project_owner")
    _add_project_member(project_id, developer_id, "developer")
    _add_project_member(project_id, manager_id, "project_owner")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Delegate Bug {uuid4().hex[:8]}", "owner_id": developer_id},
    ).json()

    missing_reason = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing"},
        headers={"Authorization": f"Bearer {manager_token}"},
    )
    delegated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing", "delegate_reason": "urgent release"},
        headers={"Authorization": f"Bearer {manager_token}"},
    )

    assert missing_reason.status_code == 422
    assert missing_reason.json()["detail"]["code"] == "DELEGATE_REASON_REQUIRED"
    assert delegated.status_code == 200
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    assert history[-1]["is_delegated"] is True
    assert history[-1]["actor_name"] == "Runtime Manager"
    assert history[-1]["delegated_owner_name"] == "Original Developer"
    assert history[-1]["delegate_reason"] == "urgent release"


def test_project_manager_starts_another_owners_project_without_delegate_audit(client: TestClient):
    owner_id, _ = _create_user("Project Lifecycle Owner", "developer")
    manager_id, manager_token = _create_user("Project Lifecycle Manager", "project_owner")
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Project Lifecycle {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    _add_project_member(project["id"], manager_id, "project_owner")

    started = client.post(
        f"/api/v1/workflow-runtime/project/{project['id']}/transition",
        json={
            "action_key": "start",
            "delegate_reason": "not a delegated work item",
            "payload": {"effective_time": "2026-07-23"},
        },
        headers={"Authorization": f"Bearer {manager_token}"},
    )

    assert started.status_code == 200, started.text
    history = client.get(f"/api/v1/projects/{project['id']}/status-operations").json()
    assert history[-1]["is_delegated"] is False
    assert history[-1]["delegate_reason"] is None
    assert history[-1]["delegated_owner_id"] is None


def test_runtime_hides_transitions_from_non_handler_and_allows_manager_delegate(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    iteration_id = _project_iteration_id(client, project_id)
    started_iteration = client.post(
        f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
        json={"action_key": "start", "payload": {"effective_time": "2026-08-19T09:00:00"}},
    )
    assert started_iteration.status_code == 200, started_iteration.text
    owner_id, _ = _create_user("Runtime Owner", "developer")
    other_id, other_token = _create_user("Runtime Other", "developer")
    manager_id, manager_token = _create_user("Runtime Lead", "project_owner")
    _add_project_member(project_id, owner_id, "developer")
    _add_project_member(project_id, other_id, "developer")
    _add_project_member(project_id, manager_id, "project_owner")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "iteration_id": iteration_id, "title": f"Visibility Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()

    other_visible = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    manager_visible = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {manager_token}"},
    )
    other_execute = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing"},
        headers={"Authorization": f"Bearer {other_token}"},
    )

    assert other_visible.status_code == 200
    assert other_visible.json() == []
    assert manager_visible.status_code == 200
    assert {"start_fixing", "close"} <= {item["action_key"] for item in manager_visible.json()}
    assert other_execute.status_code == 403


def test_runtime_manual_owner_respects_configured_roles(client: TestClient):
    config_id, project_id = _create_project_with_bug_workflow(client)
    owner_id, owner_token = _create_user("Runtime Manual Owner", "developer")
    developer_id, _ = _create_user("Runtime Next Developer", "developer")
    tester_id, _ = _create_user("Runtime Tester", "tester")
    _add_project_member(project_id, owner_id, "developer")
    _add_project_member(project_id, developer_id, "developer")
    _add_project_member(project_id, tester_id, "tester")
    db = SessionLocal()
    try:
        definition_id = _scheme_definition(client, config_id, "bug")["id"]
        transition = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == definition_id,
                WorkflowTransition.action_key == "start_fixing",
            )
            .order_by(WorkflowTransition.id.desc())
            .first()
        )
        transition.handler_rule = {
            **(transition.handler_rule or {}),
            "allow_manual_owner": True,
        }
        db.query(WorkflowTransitionRole).filter(
            WorkflowTransitionRole.transition_id == transition.id,
            WorkflowTransitionRole.purpose == "target",
        ).delete()
        db.add(
            WorkflowTransitionRole(
                transition_id=transition.id,
                role_id=_role_ids_for_capabilities("developer")[0],
                purpose="target",
                sort_order=0,
            )
        )
        db.commit()
    finally:
        db.close()
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Manual Role Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()

    listed = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert listed.status_code == 200, listed.text
    action = next(item for item in listed.json() if item["action_key"] == "start_fixing")
    assert action["eligible_assignee_ids"] == sorted([owner_id, developer_id])

    rejected = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing", "next_owner_id": tester_id},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    accepted = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "start_fixing", "next_owner_id": developer_id},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert rejected.status_code == 400
    assert accepted.status_code == 200
    assert accepted.json()["owner_id"] == developer_id


def test_runtime_manual_owner_project_member_target_role_excludes_unrelated_users(client: TestClient):
    config_id, project_id = _create_project_with_bug_workflow(client)
    owner_id, owner_token = _create_user("Runtime Target Role Owner", "developer")
    member_id, _ = _create_user("Runtime Target Role Member", "tester")
    inactive_member_id, _ = _create_user("Runtime Inactive Member", "developer")
    unrelated_id, _ = _create_user("Runtime Unrelated User", "developer")
    _add_project_member(project_id, owner_id, "developer")
    _add_project_member(project_id, member_id, "tester")
    _add_project_member(project_id, inactive_member_id, "developer")
    db = SessionLocal()
    try:
        db.query(User).filter(User.id == inactive_member_id).update({"is_active": False})
        definition_id = _scheme_definition(client, config_id, "bug")["id"]
        transition = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == definition_id,
                WorkflowTransition.action_key == "start_fixing",
            )
            .order_by(WorkflowTransition.id.desc())
            .first()
        )
        transition.handler_rule = {
            **(transition.handler_rule or {}),
            "allow_manual_owner": True,
        }
        db.query(WorkflowTransitionRole).filter(
            WorkflowTransitionRole.transition_id == transition.id,
            WorkflowTransitionRole.purpose == "target",
        ).delete()
        db.commit()
    finally:
        db.close()
    bug_response = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Target Role Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    )
    assert bug_response.status_code == 200, bug_response.text
    bug = bug_response.json()

    listed = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert listed.status_code == 200, listed.text
    action = next(item for item in listed.json() if item["action_key"] == "start_fixing")
    assert action["eligible_assignee_ids"] == sorted([owner_id, member_id])
    assert inactive_member_id not in action["eligible_assignee_ids"]
    assert unrelated_id not in action["eligible_assignee_ids"]


def test_bulk_assignment_exposes_metadata_and_assigns_all_items_atomically(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, owner_token = _create_user("Bulk Assignment Owner", "developer")
    target_id, _ = _create_user("Bulk Assignment Target", "developer")
    tester_id, _ = _create_user("Bulk Assignment Tester", "tester")
    _add_project_member(project_id, owner_id, "developer")
    _add_project_member(project_id, target_id, "developer")
    _add_project_member(project_id, tester_id, "tester")
    db = SessionLocal()
    try:
        transition = (
            db.query(WorkflowTransition)
            .filter(WorkflowTransition.action_key == "start_fixing")
            .order_by(WorkflowTransition.id.desc())
            .first()
        )
        transition.handler_rule = {
            **(transition.handler_rule or {}),
            "allow_manual_owner": True,
            "manual_owner_roles": "developer",
        }
        db.commit()
    finally:
        db.close()

    bugs = [
        client.post(
            "/api/v1/bugs",
            json={"project_id": project_id, "title": f"Bulk Bug {uuid4().hex[:8]}", "owner_id": owner_id},
        ).json()
        for _ in range(2)
    ]
    transitions = client.get(
        f"/api/v1/workflow-runtime/bug/{bugs[0]['id']}/transitions",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert transitions.status_code == 200, transitions.text
    action = next(item for item in transitions.json() if item["action_key"] == "start_fixing")
    assert action["bulk_assignment"] == {
        "supported": True,
        "requires_delegate_reason": False,
        "eligible_assignee_ids": sorted([owner_id, target_id]),
    }

    response = client.post(
        "/api/v1/workflow-runtime/assignments/batch",
        json={
            "object_type": "bug",
            "project_id": project_id,
            "next_owner_id": target_id,
            "items": [{"id": bug["id"], "transition_id": action["transition_id"]} for bug in bugs],
        },
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["completed_count"] == 2
    for bug in bugs:
        loaded = client.get(f"/api/v1/bugs/{bug['id']}").json()
        assert loaded["owner_id"] == target_id
        history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
        assert history[-1]["next_owner_id"] == target_id


def test_claim_transition_exposes_bulk_claim_metadata(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    member_id, member_token = _create_user("Bulk Claim Member", "developer")
    _add_project_member(project_id, member_id, "developer")
    requirement = client.post(
        "/api/v1/requirements",
        json={
            "project_id": project_id,
            "iteration_id": _project_iteration_id(client, project_id),
            "title": f"Bulk Claim Requirement {uuid4().hex[:8]}",
        },
    ).json()

    response = client.get(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transitions",
        headers={"Authorization": f"Bearer {member_token}"},
    )

    assert response.status_code == 200, response.text
    claim = next(item for item in response.json() if item["action_key"] == "claim")
    assert claim["bulk_claim"] == {"supported": True}


def test_bulk_claim_assigns_selected_requirements_to_current_user(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    member_id, member_token = _create_user("Bulk Claim Executor", "developer")
    _add_project_member(project_id, member_id, "developer")
    iteration_id = _project_iteration_id(client, project_id)
    requirements = [
        client.post(
            "/api/v1/requirements",
            json={"project_id": project_id, "iteration_id": iteration_id, "title": f"Bulk Claim {uuid4().hex[:8]}"},
        ).json()
        for _ in range(2)
    ]
    transitions = client.get(
        f"/api/v1/workflow-runtime/requirement/{requirements[0]['id']}/transitions",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    claim = next(item for item in transitions.json() if item["action_key"] == "claim")

    response = client.post(
        "/api/v1/workflow-runtime/claims/batch",
        json={
            "object_type": "requirement",
            "project_id": project_id,
            "items": [{"id": item["id"], "transition_id": claim["transition_id"]} for item in requirements],
        },
        headers={"Authorization": f"Bearer {member_token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["completed_count"] == 2
    assert response.json()["claimant_id"] == member_id
    for item in requirements:
        loaded = client.get(f"/api/v1/requirements/{item['id']}").json()
        assert loaded["owner_id"] == member_id


def test_default_explicit_owner_assignment_exposes_bulk_metadata(client: TestClient):
    project = client.post("/api/v1/projects", json={"name": f"Bulk Default Project {uuid4().hex[:8]}"}).json()
    manager_id, manager_token = _create_user("Bulk Default Manager", "project_owner")
    developer_id, _ = _create_user("Bulk Default Developer", "developer")
    _add_project_member(project["id"], manager_id, "project_owner")
    _add_project_member(project["id"], developer_id, "developer")
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project["id"], "iteration_id": _project_iteration_id(client, project["id"]), "title": f"Bulk Default Requirement {uuid4().hex[:8]}"},
    ).json()

    transitions = client.get(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transitions",
        headers={"Authorization": f"Bearer {manager_token}"},
    )

    assert transitions.status_code == 200, transitions.text
    assign = next(item for item in transitions.json() if item["action_key"] == "assign")
    assert assign["bulk_assignment"]["supported"] is True
    assert assign["bulk_assignment"]["eligible_assignee_ids"] == sorted([manager_id, developer_id])


def test_optional_reason_owner_change_exposes_bulk_metadata(client: TestClient):
    _, project_id = _create_project_with_bug_workflow(client)
    owner_id, owner_token = _create_user("Bulk Transfer Owner", "developer")
    target_id, _ = _create_user("Bulk Transfer Target", "developer")
    _add_project_member(project_id, owner_id, "developer")
    _add_project_member(project_id, target_id, "developer")
    db = SessionLocal()
    try:
        transition = (
            db.query(WorkflowTransition)
            .filter(WorkflowTransition.action_key == "start_fixing")
            .order_by(WorkflowTransition.id.desc())
            .first()
        )
        transition.handler_rule = {
            **(transition.handler_rule or {}),
            "allow_manual_owner": True,
            "manual_owner_roles": "developer",
        }
        transition.form_config = {
            "fields": [{"field": "reason", "label": "原因", "type": "textarea", "required": False}]
        }
        db.commit()
    finally:
        db.close()
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Bulk Transfer Bug {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()

    transitions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert transitions.status_code == 200, transitions.text
    action = next(item for item in transitions.json() if item["action_key"] == "start_fixing")
    assert action["bulk_assignment"]["supported"] is True


def test_runtime_requirement_defer_moves_tasks_and_test_cases(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Runtime Requirement Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    current_iteration = client.post(
        "/api/v1/iterations",
        json={"name": f"Runtime Current Iteration {uuid4().hex[:8]}", "project_ids": [project_id]},
    ).json()
    target_iteration = client.post(
        "/api/v1/iterations",
        json={"name": f"Runtime Target Iteration {uuid4().hex[:8]}", "project_ids": [project_id]},
    ).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={
            "project_id": project_id,
            "iteration_id": current_iteration["id"],
            "title": f"Runtime Defer Requirement {uuid4().hex[:8]}",
            "owner_id": owner_id,
        },
    ).json()
    assert _state_role(requirement["current_state_id"]) == "waiting_iteration"
    task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project_id,
            "requirement_id": requirement["id"],
            "iteration_id": current_iteration["id"],
            "title": f"Runtime Defer Task {uuid4().hex[:8]}",
        },
    ).json()
    test_case = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "requirement_id": requirement["id"],
            "iteration_id": current_iteration["id"],
            "title": f"Runtime Defer Case {uuid4().hex[:8]}",
        },
    ).json()
    _start_iteration(client, current_iteration["id"])
    _start_iteration(client, target_iteration["id"])
    assert _state_role(client.get(f"/api/v1/requirements/{requirement['id']}").json()["current_state_id"]) == "active_work"

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"target_iteration_id": target_iteration["id"], "remark": "move"}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 200
    assert deferred.json()["status_name"] == "Pending Assignment"
    assert client.get(f"/api/v1/requirements/{requirement['id']}").json()["iteration_id"] == target_iteration["id"]
    assert client.get(f"/api/v1/tasks/{task['id']}").json()["iteration_id"] == target_iteration["id"]
    assert client.get(f"/api/v1/test-cases/{test_case['id']}").json()["iteration_id"] == target_iteration["id"]
    db = SessionLocal()
    try:
        histories = db.query(WorkItemIterationHistory).filter(
            WorkItemIterationHistory.object_id.in_([requirement["id"], task["id"]]),
            WorkItemIterationHistory.iteration_id.in_([current_iteration["id"], target_iteration["id"]]),
        ).all()
        assert len(histories) == 4
        assert sum(row.left_at is not None for row in histories) == 2
        assert {row.leave_reason for row in histories if row.left_at is not None} == {"deferred"}
        assert all(row.left_by == owner_id for row in histories if row.left_at is not None)
        assert {row.enter_reason for row in histories if row.left_at is None} == {"deferred"}
    finally:
        db.close()


def test_runtime_requirement_defer_without_target_uses_another_eligible_iteration(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Runtime Pool Defer Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    source = client.post(
        "/api/v1/iterations",
        json={"name": f"Runtime pool source {uuid4().hex[:8]}", "project_ids": [project_id]},
    ).json()
    target = client.post(
        "/api/v1/iterations",
        json={"name": f"Runtime pool target {uuid4().hex[:8]}", "project_ids": [project_id]},
    ).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={
            "project_id": project_id,
            "iteration_id": source["id"],
            "title": f"Runtime pool defer requirement {uuid4().hex[:8]}",
            "owner_id": owner_id,
        },
    ).json()
    _start_iteration(client, source["id"])
    _start_iteration(client, target["id"])

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"remark": "unplanned"}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 200, deferred.text
    assert client.get(f"/api/v1/requirements/{requirement['id']}").json()["iteration_id"] == target["id"]


@pytest.mark.parametrize("terminal_side", ["source", "target"])
def test_requirement_defer_rejects_terminal_source_or_target_iteration(client: TestClient, terminal_side: str):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Terminal Defer Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    source = client.post("/api/v1/iterations", json={"name": f"Source {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    target = client.post("/api/v1/iterations", json={"name": f"Target {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "iteration_id": source["id"], "title": f"Terminal defer {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    _start_iteration(client, source["id"])
    _start_iteration(client, target["id"])
    terminal_id = source["id"] if terminal_side == "source" else target["id"]
    db = SessionLocal()
    try:
        iteration = db.query(iteration_service.Iteration).filter(iteration_service.Iteration.id == terminal_id).one()
        terminal_state_id = db.query(workflow_runtime_service.WorkflowState.id).filter(
            workflow_runtime_service.WorkflowState.definition_id == iteration.workflow_definition_id,
            workflow_runtime_service.WorkflowState.category == "terminal",
        ).first()[0]
        iteration.current_state_id = terminal_state_id
        db.commit()
    finally:
        db.close()

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"target_iteration_id": target["id"]}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 409
    assert deferred.json()["detail"]["code"] == "ITERATION_NOT_MUTABLE"


def test_requirement_defer_rejects_nonnumeric_target_iteration_id(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Invalid Defer Target Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    source = client.post("/api/v1/iterations", json={"name": f"Invalid source {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "iteration_id": source["id"], "title": f"Invalid defer {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    _start_iteration(client, source["id"])

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"target_iteration_id": "not-a-number"}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 422
    assert deferred.json()["detail"]["code"] == "INVALID_TARGET_ITERATION_ID"


def test_requirement_defer_accepts_legacy_iteration_id_alias(client: TestClient):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Legacy Defer Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    source = client.post("/api/v1/iterations", json={"name": f"Legacy source {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    target = client.post("/api/v1/iterations", json={"name": f"Legacy target {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "iteration_id": source["id"], "title": f"Legacy defer {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    _start_iteration(client, source["id"])
    _start_iteration(client, target["id"])

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"iteration_id": target["id"]}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 200
    assert client.get(f"/api/v1/requirements/{requirement['id']}").json()["iteration_id"] == target["id"]


@pytest.mark.parametrize("invalid_target", [True, 1.5])
def test_requirement_defer_rejects_boolean_and_float_target_iteration_id(client: TestClient, invalid_target):
    _, project_id = _create_project_with_requirement_workflow(client)
    owner_id, owner_token = _create_user("Strict Target Owner", "developer")
    _add_project_member(project_id, owner_id, "developer")
    source = client.post("/api/v1/iterations", json={"name": f"Strict source {uuid4().hex[:8]}", "project_ids": [project_id]}).json()
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "iteration_id": source["id"], "title": f"Strict defer {uuid4().hex[:8]}", "owner_id": owner_id},
    ).json()
    _start_iteration(client, source["id"])

    deferred = client.post(
        f"/api/v1/workflow-runtime/requirement/{requirement['id']}/transition",
        json={"action_key": "defer", "payload": {"iteration_id": invalid_target}},
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert deferred.status_code == 422
    assert deferred.json()["detail"]["code"] == "INVALID_TARGET_ITERATION_ID"


@pytest.mark.parametrize("bug_type,is_real_bug,expected_status", [
    ("code_issue", True, "修复中"),
    ("configuration_issue", True, "修复中"),
    ("data_issue", True, "修复中"),
    ("environment_issue", None, "待验证"),
    ("requirement_issue", None, "待验证"),
    ("design_as_intended", False, "待验证"),
    ("duplicate_issue", False, "待验证"),
    ("cannot_reproduce", False, "待验证"),
    ("operation_issue", False, "待验证"),
])
def test_runtime_routes_bug_type_to_target_status_and_records_resolution(
    client: TestClient, bug_type: str, is_real_bug: bool | None, expected_status: str,
):
    project_id = client.post(
        "/api/v1/projects",
        json={"name": f"Default Bug Routing Project {uuid4().hex[:8]}"},
    ).json()["id"]
    developer_id, developer_token = _create_user("Bug Router", "developer")
    _add_project_member(project_id, developer_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Bug route {uuid4().hex[:8]}", "owner_id": developer_id},
    ).json()

    executed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "confirm_bug_type",
            "payload": {"selected_values": {"bug_type": bug_type},
                        **({"remark": "已核对分类依据，请测试复核"} if expected_status == "待验证" else {})},
        },
        headers={"Authorization": f"Bearer {developer_token}"},
    )

    assert executed.status_code == 200, executed.text
    assert executed.json()["status_name"] == expected_status
    assert executed.json()["resolved_target_status"] == expected_status
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    assert history[-1]["resolved_target_status"] == expected_status
    assert history[-1]["to_state_id"] == executed.json()["resolved_target_state_id"]
    assert history[-1]["selected_values"]["bug_type"] == bug_type
    assert history[-1]["selected_values"]["is_real_bug"] is is_real_bug
    assert history[-1]["selected_values"]["direct_to_verification"] is (expected_status == "待验证")
    detail = client.get(f"/api/v1/bugs/{bug['id']}").json()
    assert detail["bug_type"] == bug_type
    assert detail["status_name"] == expected_status
    assert detail["owner_id"] == history[-1]["next_owner_id"]


@pytest.mark.parametrize("submit_mode", ["disabled", "from_review"])
@pytest.mark.parametrize("bug_type", ["code_issue", "duplicate_issue"])
def test_review_workflow_lists_actions_and_routes_bug_type_without_bypassing_repair(client, submit_mode, bug_type):
    config = _create_system_template_scheme(client, f"Review routing {uuid4().hex[:8]}")
    _enable_scheme(client, config["id"])
    definition = _scheme_definition(client, config["id"], "bug")
    project = client.post("/api/v1/projects", json={"name": f"Review project {uuid4().hex[:8]}", "assignee_rule_config_id": config["id"]}).json()
    owner_id, token = _create_user("Review route handler", "developer")
    _add_project_member(project["id"], owner_id, "developer")
    bug = client.post("/api/v1/bugs", json={"project_id": project["id"], "title": "Review routing regression", "owner_id": owner_id}).json()
    with SessionLocal() as db:
        repair_id = db.query(WorkflowState.id).filter_by(definition_id=definition["id"], state_role="active_work").scalar()
        verify_id = db.query(WorkflowTransition.from_state_id).filter_by(definition_id=definition["id"], action_key="verification_passed").scalar()
        review = WorkflowState(definition_id=definition["id"], status_name="Code Review")
        db.add(review)
        db.flush()
        submit = db.query(WorkflowTransition).filter_by(definition_id=definition["id"], action_key="submit_verification").one()
        if submit_mode == "disabled":
            submit.enabled = False
        else:
            submit.from_state_id = review.id
        db.add(WorkflowTransition(definition_id=definition["id"], action_key="submit_review", action_name="提交评审",
                                  from_state_id=repair_id, to_state_id=review.id, allowed_roles="current_handler"))
        db.commit()
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get(f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions", headers=headers)
    assert response.status_code == 200, response.text
    actions = response.json()
    assert "submit_review" in {item["action_key"] for item in actions}
    assert "submit_verification" not in {item["action_key"] for item in actions}
    confirm = next(item for item in actions if item["action_key"] == "confirm_bug_type")
    assert set(confirm["allowed_target_state_ids"]) == {repair_id, verify_id}
    payload = {"bug_type": bug_type}
    if bug_type == "duplicate_issue":
        payload["remark"] = "与已登记的问题重复，请核对原单"
    executed = client.post(f"/api/v1/workflow-runtime/bug/{bug['id']}/transition", headers=headers,
                           json={"transition_id": confirm["transition_id"], "payload": payload})
    assert executed.status_code == 200, executed.text
    assert executed.json()["resolved_target_state_id"] == (repair_id if bug_type == "code_issue" else verify_id)


def test_batch_api_keeps_healthy_actions_when_another_bug_has_invalid_state_references(client):
    project = client.post("/api/v1/projects", json={"name": f"Partial actions {uuid4().hex[:8]}"}).json()
    owner_id, token = _create_user("Partial actions handler", "developer")
    _add_project_member(project["id"], owner_id, "developer")
    bugs = [client.post("/api/v1/bugs", json={"project_id": project["id"], "title": f"Batch bug {i}", "owner_id": owner_id}).json() for i in range(2)]
    with SessionLocal() as db:
        invalid = db.get(Bug, bugs[0]["id"])
        invalid.current_state_id = db.query(WorkflowState.id).filter(WorkflowState.definition_id != invalid.workflow_definition_id).first()[0]
        db.commit()
    headers = {"Authorization": f"Bearer {token}"}
    response = client.post("/api/v1/workflow-runtime/transitions/batch", headers=headers,
                           json={"items": [{"object_type": "bug", "id": bug["id"]} for bug in bugs]})
    assert response.status_code == 200, response.text
    invalid, healthy = response.json()["items"]
    assert invalid["error"]["message"]
    assert invalid["transitions"] == []
    assert healthy["error"] is None
    single = client.get(f"/api/v1/workflow-runtime/bug/{bugs[1]['id']}/transitions", headers=headers)
    assert single.status_code == 200, single.text
    assert healthy["transitions"] == single.json()
    assert "submit_verification" in {item["action_key"] for item in healthy["transitions"]}


def test_bug_routing_modes_reject_forged_targets_and_audit_reclassification(client: TestClient):
    project_id = client.post(
        "/api/v1/projects",
        json={"name": f"Routing Mode Project {uuid4().hex[:8]}"},
    ).json()["id"]
    handler_id, handler_token = _create_user("Routing Mode Handler", "developer")
    manager_id, manager_token = _create_user("Routing Mode Manager", "project_owner")
    _add_project_member(project_id, handler_id, "developer")
    _add_project_member(project_id, manager_id, "project_owner")

    automatic_bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Automatic Bug {uuid4().hex[:8]}", "owner_id": handler_id},
    ).json()
    automatic_actions = client.get(
        f"/api/v1/workflow-runtime/bug/{automatic_bug['id']}/transitions",
        headers={"Authorization": f"Bearer {handler_token}"},
    ).json()
    automatic_confirm = next(item for item in automatic_actions if item["action_key"] == "confirm_bug_type")
    pending_verification_id = next(
        item["id"] for item in automatic_confirm["allowed_target_states"] if item["status_name"] == "待验证"
    )
    forged_automatic = client.post(
        f"/api/v1/workflow-runtime/bug/{automatic_bug['id']}/transition",
        json={
            "action_key": "confirm_bug_type",
            "selected_target_state_id": pending_verification_id,
            "payload": {"selected_values": {"bug_type": "code_issue"}},
        },
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    assert forged_automatic.status_code == 422
    assert client.get(f"/api/v1/bugs/{automatic_bug['id']}").json()["status_name"] == "修复中"

    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": f"Override Bug {uuid4().hex[:8]}", "owner_id": handler_id},
    ).json()
    confirmed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "confirm_bug_type", "payload": {"selected_values": {"bug_type": "code_issue"}}},
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    assert confirmed.status_code == 200
    reclassify_actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {handler_token}"},
    ).json()
    reclassify = next(item for item in reclassify_actions if item["action_key"] == "reclassify_bug_type")
    target_ids = {item["status_name"]: item["id"] for item in reclassify["allowed_target_states"]}

    forbidden_override = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "reclassify_bug_type",
            "selected_target_state_id": target_ids["待验证"],
            "override_reason": "force verification",
            "payload": {"reason": "classification review", "selected_values": {"bug_type": "configuration_issue"}},
        },
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    assert forbidden_override.status_code == 403

    db = SessionLocal()
    try:
        stored = db.query(Bug).filter(Bug.id == bug["id"]).one()
        stored.owner_id = manager_id
        stored.bug_type = "code_issue"
        db.commit()
    finally:
        db.close()

    allowed_override = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "reclassify_bug_type",
            "selected_target_state_id": target_ids["修复中"],
            "override_reason": "keep repair active",
            "payload": {"reason": "duplicate evidence needs repair", "selected_values": {"bug_type": "duplicate_issue"}},
        },
        headers={"Authorization": f"Bearer {manager_token}"},
    )
    assert allowed_override.status_code == 200
    assert allowed_override.json()["default_target_status"] == "待验证"
    assert allowed_override.json()["resolved_target_status"] == "修复中"
    assert allowed_override.json()["resolved_target_state_id"] == target_ids["修复中"]
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    operation = history[-1]
    assert operation["reason"] == "duplicate evidence needs repair"
    assert operation["override_reason"] == "keep repair active"
    assert operation["selected_values"]["old_bug_type"] == "code_issue"
    assert operation["selected_values"]["new_bug_type"] == "duplicate_issue"
    assert operation["selected_values"]["direct_to_verification"] is False
    assert operation["selected_values"]["classification_note"] == "duplicate evidence needs repair"
    assert operation["selected_values"]["old_status"] == "修复中"
    assert operation["selected_values"]["default_target_status"] == "待验证"
    assert operation["selected_values"]["resolved_target_status"] == "修复中"


def test_manual_routing_mode_requires_an_allowed_target_status(client: TestClient):
    config = _create_system_template_scheme(client, f"Manual Routing Config {uuid4().hex[:8]}")
    definition = _scheme_definition(client, config["id"], "bug")
    graph = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {
                    "id": -1,
                    "status_name": "Pending",
                    "category": "start",
                    "state_role": "unassigned",
                    "x": 100,
                    "y": 100,
                },
                {
                    "id": -2,
                    "status_name": "Fixing",
                    "category": "normal",
                    "state_role": "active_work",
                    "x": 300,
                    "y": 100,
                },
                {
                    "id": -4,
                    "status_name": "Waiting",
                    "category": "normal",
                    "state_role": "waiting_iteration",
                    "x": 200,
                    "y": 180,
                },
                {"id": -3, "status_name": "Verify", "category": "normal", "x": 500, "y": 100},
            ],
            "transitions": [
                {
                    "action_key": "confirm_bug_type",
                    "action_name": "Manual classification",
                    "from_state_id": -2,
                    "to_state_id": -2,
                    "handler_rule": {"target_type": "keep_current", "fallback_type": "keep_current"},
                    "condition_config": {
                        "routing_mode": "manual_allowed",
                        "field": "bug_type",
                        "routes": {"code_issue": -2, "duplicate_issue": -3},
                    },
                    "form_config": {
                        "fields": [{"field": "bug_type", "label": "Bug Type", "type": "select", "required": True}]
                    },
                }
            ],
        },
    )
    assert graph.status_code == 200
    verify_state_id = next(item["id"] for item in graph.json()["states"] if item["status_name"] == "Verify")
    fixing_state_id = next(item["id"] for item in graph.json()["states"] if item["status_name"] == "Fixing")
    _enable_scheme(client, config["id"])
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Manual Routing Project {uuid4().hex[:8]}", "assignee_rule_config_id": config["id"]},
    ).json()
    handler_id, handler_token = _create_user("Manual Routing Handler", "developer")
    _add_project_member(project["id"], handler_id, "developer")

    first_bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project["id"], "title": f"Manual Missing Target {uuid4().hex[:8]}", "owner_id": handler_id},
    ).json()
    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{first_bug['id']}/transitions",
        headers={"Authorization": f"Bearer {handler_token}"},
    ).json()
    manual_action = next(item for item in actions if item["action_key"] == "confirm_bug_type")
    assert {
        (item["id"], item["status_name"])
        for item in manual_action["allowed_target_states"]
    } == {(fixing_state_id, "Fixing"), (verify_state_id, "Verify")}
    missing_target = client.post(
        f"/api/v1/workflow-runtime/bug/{first_bug['id']}/transition",
        json={"action_key": "confirm_bug_type", "payload": {"selected_values": {"bug_type": "code_issue"}}},
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    assert missing_target.status_code == 422

    second_bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project["id"], "title": f"Manual Selected Target {uuid4().hex[:8]}", "owner_id": handler_id},
    ).json()
    selected = client.post(
        f"/api/v1/workflow-runtime/bug/{second_bug['id']}/transition",
        json={
            "action_key": "confirm_bug_type",
            "selected_target_state_id": verify_state_id,
            "payload": {"selected_values": {"bug_type": "code_issue"}},
        },
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    assert selected.status_code == 200
    assert selected.json()["default_target_state_id"] == fixing_state_id
    assert selected.json()["resolved_target_state_id"] == verify_state_id
    assert selected.json()["status_name"] == "Verify"


def test_runtime_submit_confirmation_moves_bug_fix_task_to_confirmation_handler(client: TestClient):
    config = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": f"Task Runtime Config {uuid4().hex[:8]}",
            "requirement_owner_role_ids": _role_ids_for_capabilities("product_owner"),
            "task_owner_role_ids": _role_ids_for_capabilities("developer"),
            "test_case_tester_role_ids": _role_ids_for_capabilities("tester"),
            "test_run_owner_role_ids": _role_ids_for_capabilities("tester"),
            "bug_owner_role_ids": _role_ids_for_capabilities("developer"),
            "creation_mode": "template",
            "template_source": {"source_type": "system", "source_id": "system-standard"},
        },
    )
    assert config.status_code == 201
    _enable_scheme(client, config.json()["id"])
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Task Runtime Project {uuid4().hex[:8]}", "assignee_rule_config_id": config.json()["id"]},
    )
    assert project.status_code == 200
    developer_id, developer_token = _create_user("Task Runtime Developer", "developer")
    confirmer_id, confirmer_token = _create_user("Task Runtime Owner", "project_owner")
    _add_project_member(project.json()["id"], developer_id, "developer")
    _add_project_member(project.json()["id"], confirmer_id, "project_owner")
    iteration_id = _project_iteration_id(client, project.json()["id"])
    task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project.json()["id"],
            "iteration_id": iteration_id,
            "title": f"Task runtime {uuid4().hex[:8]}",
            "task_type": "bug_fix",
            "owner_id": developer_id,
        },
    ).json()
    source_bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project.json()["id"],
            "iteration_id": iteration_id,
            "task_id": task["id"],
            "title": f"Task runtime source bug {uuid4().hex[:8]}",
            "proposer": "External Reporter",
        },
    )
    assert source_bug.status_code == 200, source_bug.text
    db = SessionLocal()
    try:
        db.query(Bug).filter(Bug.id == source_bug.json()["id"]).update({"verified_by": confirmer_id})
        db.commit()
    finally:
        db.close()
    _start_iteration(client, iteration_id)

    executed = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={"action_key": "submit_confirmation", "payload": {"remark": "ready for review"}},
        headers={"Authorization": f"Bearer {developer_token}"},
    )

    assert executed.status_code == 200
    assert executed.json()["status_name"] == "待确认"
    assert executed.json()["owner_id"] == confirmer_id
    returned = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={"action_key": "return_rework", "payload": {"reason": "needs rework"}},
        headers={"Authorization": f"Bearer {confirmer_token}"},
    )
    assert returned.status_code == 200
    assert returned.json()["status_name"] == "处理中"
    assert returned.json()["owner_id"] == developer_id
    history = client.get(f"/api/v1/tasks/{task['id']}/status-operations").json()
    submit_operation = next(item for item in history if item["action"] == "submit_confirmation")
    routing = submit_operation["selected_values"]["handler_routing"]
    assert routing["previous_owner_id"] == developer_id
    assert routing["resolved_default_owner_id"] == confirmer_id
    assert routing["final_owner_id"] == confirmer_id
    assert routing["manual_override"] is False


def test_ownerless_runtime_actions_require_project_membership_and_allow_system_admin(client: TestClient):
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Runtime Permission Project {uuid4().hex[:8]}"},
    ).json()
    member_id, member_token = _create_user("Runtime Claim Member", "developer")
    outsider_id, outsider_token = _create_user("Runtime Claim Outsider", "developer")
    admin_id, admin_token = _create_user("Runtime Assignment Admin", "system_admin")
    _add_project_member(project["id"], member_id, "developer")

    claim_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Runtime Claim Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": None,
        },
    ).json()
    assign_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Runtime Assign Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": None,
        },
    ).json()

    outsider_actions = client.get(
        f"/api/v1/workflow-runtime/task/{claim_task['id']}/transitions",
        headers={"Authorization": f"Bearer {outsider_token}"},
    )
    outsider_claim = client.post(
        f"/api/v1/workflow-runtime/task/{claim_task['id']}/transition",
        json={"action_key": "claim"},
        headers={"Authorization": f"Bearer {outsider_token}"},
    )
    member_actions = client.get(
        f"/api/v1/workflow-runtime/task/{claim_task['id']}/transitions",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    member_claim = client.post(
        f"/api/v1/workflow-runtime/task/{claim_task['id']}/transition",
        json={"action_key": "claim"},
        headers={"Authorization": f"Bearer {member_token}"},
    )
    admin_actions = client.get(
        f"/api/v1/workflow-runtime/task/{assign_task['id']}/transitions",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    admin_assign = client.post(
        f"/api/v1/workflow-runtime/task/{assign_task['id']}/transition",
        json={"action_key": "assign", "next_owner_id": member_id, "payload": {"reason": "admin assignment"}},
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    assert outsider_id != member_id
    assert outsider_actions.status_code == 200
    assert outsider_actions.json() == []
    assert outsider_claim.status_code == 403
    assert "claim" in {item["action_key"] for item in member_actions.json()}
    assert member_claim.status_code == 200
    assert member_claim.json()["owner_id"] == member_id
    assert "assign" in {item["action_key"] for item in admin_actions.json()}
    assert admin_assign.status_code == 200
    assert admin_assign.json()["owner_id"] == member_id
    assert _state_role(admin_assign.json()["current_state_id"]) == "waiting_iteration"


def test_scoped_workflow_does_not_fallback_to_system_action(client: TestClient):
    config = _create_system_template_scheme(client, f"Authoritative Workflow {uuid4().hex[:8]}")
    _enable_scheme(client, config["id"])
    project = client.post(
        "/api/v1/projects",
        json={
            "name": f"Authoritative Project {uuid4().hex[:8]}",
            "assignee_rule_config_id": config["id"],
        },
    ).json()
    definition = _scheme_definition(client, config["id"], "task")
    existing_graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}").json()
    graph = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": existing_graph["definition"]["initial_state_id"],
            "states": existing_graph["states"],
            "transitions": [
                {
                    **{key: value for key, value in item.items() if key != "definition_id"},
                    "enabled": False,
                    "ui_config": {
                        key: value
                        for key, value in (item.get("ui_config") or {}).items()
                        if key not in {"hidden", "list_priority", "visible_in_detail", "visible_in_list"}
                    },
                }
                for item in existing_graph["transitions"]
            ],
        },
    )
    assert graph.status_code == 200, graph.text
    member_id, member_token = _create_user("Authoritative Member", "developer")
    _add_project_member(project["id"], member_id, "developer")
    task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Authoritative Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": None,
        },
    ).json()

    listed = client.get(
        f"/api/v1/workflow-runtime/task/{task['id']}/transitions",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    executed = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={"action_key": "claim"},
        headers={"Authorization": f"Bearer {member_token}"},
    )

    assert listed.status_code == 200
    assert listed.json() == []
    assert executed.status_code == 422
    assert executed.json()["detail"] == {
        "code": "REQUEST_VALIDATION_ERROR",
        "message": "请求参数不符合要求",
    }


def test_runtime_owner_transfer_and_admin_change_handler_are_atomic_and_audited(client: TestClient):
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Ownership Runtime Project {uuid4().hex[:8]}"},
    ).json()
    handler_id, handler_token = _create_user("Ownership Runtime Handler", "developer")
    target_id, _ = _create_user("Ownership Runtime Target", "developer")
    admin_id, admin_token = _create_user("Ownership Runtime Admin", "system_admin")
    _add_project_member(project["id"], handler_id, "developer")
    _add_project_member(project["id"], target_id, "developer")
    iteration_id = _project_iteration_id(client, project["id"])
    task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "iteration_id": iteration_id,
            "title": f"Ownership Runtime Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": handler_id,
        },
    ).json()
    _start_iteration(client, iteration_id)

    transferred = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={
            "action_key": "transfer",
            "next_owner_id": target_id,
            "payload": {"reason": "handoff for implementation"},
        },
        headers={"Authorization": f"Bearer {handler_token}"},
    )
    changed = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={
            "action_key": "change_handler",
            "next_owner_id": handler_id,
            "delegate_reason": "administrative correction",
            "payload": {"reason": "restore original handler"},
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    assert transferred.status_code == 200
    assert transferred.json()["status_name"] == "处理中"
    assert transferred.json()["owner_id"] == target_id
    assert changed.status_code == 200
    assert changed.json()["status_name"] == "处理中"
    assert changed.json()["owner_id"] == handler_id
    history = client.get(f"/api/v1/tasks/{task['id']}/status-operations").json()
    transfer_operation = next(item for item in history if item["action"] == "transfer")
    change_operation = next(item for item in history if item["action"] == "change_handler")
    assert transfer_operation["from_state_name"] == transfer_operation["to_state_name"] == "处理中"
    assert transfer_operation["actor_id"] == handler_id
    assert transfer_operation["reason"] == "handoff for implementation"
    assert transfer_operation["next_owner_id"] == target_id
    assert f"{handler_id} -> {target_id}" in transfer_operation["remark"]
    assert change_operation["actor_id"] == admin_id
    assert change_operation["reason"] == "restore original handler"
    assert change_operation["next_owner_id"] == handler_id
    assert change_operation["delegate_reason"] == "administrative correction"
    assert f"{target_id} -> {handler_id}" in change_operation["remark"]


def test_bug_from_test_execution_routes_repair_and_verification_handlers_separately(client: TestClient):
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Test Source Routing Project {uuid4().hex[:8]}"},
    ).json()
    repair_id, repair_token = _create_user("Test Source Repair", "developer")
    default_tester_id, _ = _create_user("Test Source Default Tester", "tester")
    executor_id, executor_token = _create_user("Test Source Executor", "tester")
    _add_project_member(project["id"], repair_id, "developer")
    _add_project_member(project["id"], default_tester_id, "tester", sort_order=0)
    _add_project_member(project["id"], executor_id, "tester", sort_order=10)
    iteration_id = _project_iteration_id(client, project["id"])
    started_iteration = client.post(
        f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
        json={"action_key": "start"},
    )
    assert started_iteration.status_code == 200, started_iteration.text
    requirement = client.post(
        "/api/v1/requirements",
        json={
            "project_id": project["id"],
            "iteration_id": iteration_id,
            "title": f"Test Source Requirement {uuid4().hex[:8]}",
            "owner_id": repair_id,
        },
    ).json()
    test_case = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project["id"],
            "requirement_id": requirement["id"],
            "title": f"Test Source Case {uuid4().hex[:8]}",
            "default_tester_id": default_tester_id,
        },
        headers={"Authorization": f"Bearer {executor_token}"},
    ).json()
    execution = client.post(
        f"/api/v1/test-cases/{test_case['id']}/executions",
        json={"steps_result_json": [{"result": "failed", "actual": "failure"}]},
        headers={"Authorization": f"Bearer {executor_token}"},
    )
    assert execution.status_code == 200
    assert execution.json()["executor_id"] == executor_id
    bug = client.post(
        f"/api/v1/test-cases/{test_case['id']}/bugs",
        json={"title": f"Test Source Bug {uuid4().hex[:8]}", "bug_type": "code_issue"},
        headers={"Authorization": f"Bearer {executor_token}"},
    )
    assert bug.status_code == 200
    assert bug.json()["owner_id"] == repair_id
    assert bug.json()["proposer"] == "Test Source Executor"
    assert bug.json()["primary_component"] is None
    db = SessionLocal()
    try:
        persisted_bug = db.query(Bug).filter(Bug.id == bug.json()["id"]).first()
        assert workflow_runtime_service._bug_test_executor_id(db, persisted_bug) == executor_id
        submit_transition = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == persisted_bug.workflow_definition_id,
                WorkflowTransition.action_key == "submit_verification",
            )
            .first()
        )
        assert submit_transition.handler_rule["target_type"] == "bug_verifier"
    finally:
        db.close()

    classified = client.post(
        f"/api/v1/workflow-runtime/bug/{bug.json()['id']}/transition",
        json={"action_key": "confirm_bug_type", "payload": {"selected_values": {"bug_type": "code_issue"}}},
        headers={"Authorization": f"Bearer {repair_token}"},
    )
    assert classified.status_code == 200, classified.text
    submitted = client.post(
        f"/api/v1/workflow-runtime/bug/{bug.json()['id']}/transition",
        json={"action_key": "submit_verification", "payload": {"reason": "fixed"}},
        headers={"Authorization": f"Bearer {repair_token}"},
    )
    assert submitted.status_code == 200, submitted.text
    submit_history = client.get(f"/api/v1/bugs/{bug.json()['id']}/status-operations").json()
    submit_routing = next(item for item in submit_history if item["action"] == "submit_verification")["selected_values"]["handler_routing"]
    assert submit_routing["source_rule"] == "bug_verifier:test_executor"
    failed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug.json()['id']}/transition",
        json={"action_key": "verification_failed", "payload": {"reason": "still reproducible"}},
        headers={"Authorization": f"Bearer {executor_token}"},
    )

    assert submitted.json()["status_name"] == "待验证"
    assert submitted.json()["owner_id"] == executor_id
    assert failed.status_code == 200
    assert _state_role(failed.json()["current_state_id"]) == "unassigned"
    assert failed.json()["owner_id"] == repair_id
    history = client.get(f"/api/v1/bugs/{bug.json()['id']}/status-operations").json()
    submit_operation = next(item for item in history if item["action"] == "submit_verification")
    routing = submit_operation["selected_values"]["handler_routing"]
    assert routing["source_rule"] == "bug_verifier:test_executor"
    assert routing["previous_owner_id"] == repair_id
    assert routing["resolved_default_owner_id"] == executor_id


def test_submit_confirmation_defaults_to_the_project_owner(client: TestClient):
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Missing Confirmer Project {uuid4().hex[:8]}"},
    ).json()
    developer_id, developer_token = _create_user("Missing Confirmer Developer", "developer")
    _add_project_member(project["id"], developer_id, "developer")
    iteration_id = _project_iteration_id(client, project["id"])
    task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "iteration_id": iteration_id,
            "title": f"Missing Confirmer Task {uuid4().hex[:8]}",
            "task_type": "bug_fix",
            "owner_id": developer_id,
        },
    ).json()
    _start_iteration(client, iteration_id)

    response = client.post(
        f"/api/v1/workflow-runtime/task/{task['id']}/transition",
        json={"action_key": "submit_confirmation", "payload": {"reason": "ready"}},
        headers={"Authorization": f"Bearer {developer_token}"},
    )

    assert response.status_code == 200
    assert response.json()["status_name"] == "待确认"
    assert response.json()["owner_id"] is not None


def test_task_confirmation_routes_all_branches_and_records_manual_override(client: TestClient):
    config = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": f"Branch Confirmation Config {uuid4().hex[:8]}",
            "requirement_owner_role_ids": _role_ids_for_capabilities("product_owner"),
            "task_owner_role_ids": _role_ids_for_capabilities("developer"),
            "test_case_tester_role_ids": _role_ids_for_capabilities("tester"),
            "test_run_owner_role_ids": _role_ids_for_capabilities("tester"),
            "bug_owner_role_ids": _role_ids_for_capabilities("developer"),
            "creation_mode": "template",
            "template_source": {"source_type": "system", "source_id": "system-standard"},
        },
    ).json()
    task_definition = _scheme_definition(client, config["id"], "task")
    graph = client.put(
        f"/api/v1/workflow-definitions/{task_definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "Pending Assignment", "category": "start", "state_role": "unassigned"},
                {"id": -2, "status_name": "In Processing", "category": "normal", "state_role": "active_work"},
                {"id": -4, "status_name": "Waiting Iteration", "category": "normal", "state_role": "waiting_iteration"},
                {"id": -3, "status_name": "Pending Confirmation", "category": "normal"},
            ],
            "transitions": [
                {
                        "action_key": "claim",
                        "action_name": "Claim",
                        "from_state_id": -1,
                        "to_state_id": -4,
                        "allowed_roles": "project_member",
                        "handler_rule": {"target_type": "actor", "fallback_type": "keep_current"},
                    },
                    {
                        "action_key": "start_iteration",
                        "action_name": "Start Iteration",
                        "from_state_id": -4,
                        "to_state_id": -2,
                        "handler_rule": {"target_type": "keep_current", "fallback_type": "keep_current"},
                    },
                {
                    "action_key": "submit_confirmation",
                    "action_name": "Submit Confirmation",
                    "from_state_id": -2,
                    "to_state_id": -3,
                    "handler_rule": {
                        "target_type": "task_confirmation",
                        "fallback_type": "project_role",
                        "fallback_roles": "project_owner",
                        "allow_manual_owner": True,
                    },
                },
            ],
        },
    )
    assert graph.status_code == 200, graph.text
    _enable_scheme(client, config["id"])
    project = client.post(
        "/api/v1/projects",
        json={"name": f"Branch Confirmation Project {uuid4().hex[:8]}", "assignee_rule_config_id": config["id"]},
    ).json()
    executor_id, executor_token = _create_user("Branch Executor", "developer")
    requirement_owner_id, _ = _create_user("Branch Requirement Owner", "product_owner")
    bug_verifier_id, _ = _create_user("Branch Bug Verifier", "tester")
    test_owner_id, _ = _create_user("Branch Test Owner", "tester")
    standalone_creator_id, standalone_creator_token = _create_user("Branch Standalone Creator", "developer")
    manual_owner_id, _ = _create_user("Branch Manual Confirmer", "tester")
    for index, (user_id, role) in enumerate(
        [
            (executor_id, "developer"),
            (requirement_owner_id, "product_owner"),
            (bug_verifier_id, "tester"),
            (test_owner_id, "tester"),
            (standalone_creator_id, "developer"),
            (manual_owner_id, "tester"),
        ]
    ):
        _add_project_member(project["id"], user_id, role, sort_order=index)

    iteration_id = _project_iteration_id(client, project["id"])
    requirement = client.post(
        "/api/v1/requirements",
        json={"project_id": project["id"], "iteration_id": iteration_id, "title": f"Branch Requirement {uuid4().hex[:8]}", "owner_id": requirement_owner_id},
    ).json()
    requirement_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "requirement_id": requirement["id"],
            "title": f"Requirement Branch Task {uuid4().hex[:8]}",
            "task_type": "requirement_implementation",
            "owner_id": executor_id,
        },
    ).json()
    bug_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Bug Branch Task {uuid4().hex[:8]}",
            "task_type": "bug_fix",
            "owner_id": executor_id,
        },
    ).json()
    source_bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project["id"],
            "iteration_id": iteration_id,
            "task_id": bug_task["id"],
            "title": f"Branch Source Bug {uuid4().hex[:8]}",
            "proposer": "External Reporter",
            "owner_id": executor_id,
        },
    )
    assert source_bug.status_code == 200, source_bug.text
    test_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Test Branch Task {uuid4().hex[:8]}",
            "task_type": "test_support",
            "owner_id": executor_id,
        },
    ).json()
    standalone_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Standalone Branch Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": standalone_creator_id,
        },
        headers={"Authorization": f"Bearer {standalone_creator_token}"},
    ).json()
    manual_task = client.post(
        "/api/v1/tasks",
        json={
            "project_id": project["id"],
            "title": f"Manual Branch Task {uuid4().hex[:8]}",
            "task_type": "standalone_operation",
            "owner_id": standalone_creator_id,
        },
        headers={"Authorization": f"Bearer {standalone_creator_token}"},
    ).json()
    db = SessionLocal()
    try:
        db.query(Bug).filter(Bug.id == source_bug.json()["id"]).update({"verified_by": bug_verifier_id})
        test_run = RunModel(project_id=project["id"], name=f"Branch Test Run {uuid4().hex[:8]}", test_owner_id=test_owner_id)
        db.add(test_run)
        db.flush()
        db.add(
            ObjectRelation(
                source_type="test_run",
                source_id=test_run.id,
                target_type="task",
                target_id=test_task["id"],
                relation_type="linked_task",
                creator_id=executor_id,
            )
        )
        db.commit()
    finally:
        db.close()

    _start_iteration(client, iteration_id)

    expected = [
        (requirement_task, executor_token, requirement_owner_id),
        (bug_task, executor_token, bug_verifier_id),
        (test_task, executor_token, test_owner_id),
        (standalone_task, standalone_creator_token, standalone_creator_id),
    ]
    for task, token, expected_owner_id in expected:
        response = client.post(
            f"/api/v1/workflow-runtime/task/{task['id']}/transition",
            json={"action_key": "submit_confirmation", "payload": {"reason": "branch confirmation"}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["owner_id"] == expected_owner_id

    manual = client.post(
        f"/api/v1/workflow-runtime/task/{manual_task['id']}/transition",
        json={
            "action_key": "submit_confirmation",
            "next_owner_id": manual_owner_id,
            "override_reason": "specialist review",
        },
        headers={"Authorization": f"Bearer {standalone_creator_token}"},
    )
    assert manual.status_code == 200
    assert manual.json()["owner_id"] == manual_owner_id
    operation = client.get(f"/api/v1/tasks/{manual_task['id']}/status-operations").json()[-1]
    routing = operation["selected_values"]["handler_routing"]
    assert routing["resolved_default_owner_id"] == standalone_creator_id
    assert routing["final_owner_id"] == manual_owner_id
    assert routing["manual_override"] is True
    assert routing["override_reason"] == "specialist review"
