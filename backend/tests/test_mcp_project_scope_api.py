from uuid import uuid4

import pytest

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.project_member import ProjectMember
from app.models.user import User
from app.services.role_capability_service import role_id_for_capability


ANONYMOUS = {"X-Test-No-Auth": "1"}


def _post(client, resource, **payload):
    response = client.post(f"/api/v1/{resource}", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _project(client, **fields):
    return _post(client, "projects", name=f"Scope {uuid4().hex[:8]}", **fields)["id"]


def _iteration(client, *project_ids):
    return _post(client, "iterations", name=f"Scope {uuid4().hex[:8]}", project_ids=list(project_ids))["id"]


def _requirement(client, project_id, iteration_id):
    return _post(client, "requirements", project_id=project_id, iteration_id=iteration_id, title="Requirement")["id"]


def _worker(*project_ids):
    with SessionLocal() as db:
        user = User(username=f"scope-{uuid4().hex[:14]}", full_name="Scope User", password_hash="unused", is_active=True)
        db.add(user)
        db.flush()
        role_id = role_id_for_capability(db, "developer")
        assert role_id is not None
        for project_id in project_ids:
            db.add(ProjectMember(project_id=project_id, user_id=user.id, role_id=role_id))
        db.commit()
        return user.id, {"Authorization": f"Bearer {create_access_token(user.username)}"}


def test_validation_reads_respect_each_related_projects_scope(client):
    visible = _project(client)
    private = _project(client)
    iteration_id = _iteration(client, visible, private)
    requirement_id = _requirement(client, visible, iteration_id)
    private_requirement_id = _requirement(client, private, iteration_id)
    _, actor = _worker(visible)
    case_id = _post(client, "test-cases", project_id=visible, requirement_id=requirement_id, title="Visible case")["id"]
    _post(client, "test-cases", project_id=private, requirement_id=requirement_id, title="Private case")
    open_bug_id = _post(client, "bugs", project_id=visible, iteration_id=iteration_id,
                        test_case_id=case_id, title="Visible defect")["id"]
    hidden_bug_id = _post(client, "bugs", project_id=private, iteration_id=iteration_id,
                          test_case_id=case_id, title="Private defect")["id"]
    paths = {
        "visible_requirement": f"/api/v1/requirements/{requirement_id}/validation-cases",
        "private_requirement": f"/api/v1/requirements/{private_requirement_id}/validation-cases",
        "visible_bug": f"/api/v1/bugs/{open_bug_id}/validation-context",
        "private_bug": f"/api/v1/bugs/{hidden_bug_id}/validation-context",
    }

    for path in paths.values():
        assert client.get(path, headers=ANONYMOUS).status_code == 401
    for name in ("private_requirement", "private_bug"):
        assert client.get(paths[name], headers=actor).status_code == 403
    for name in ("visible_requirement", "visible_bug"):
        result = client.get(paths[name], headers=actor)
        assert result.status_code == 200, result.text
        assert [item["id"] for item in result.json()["items"]] == [case_id]
        assert result.json()["items"][0]["open_bug_count"] == 1
    assert client.get(paths["visible_bug"], headers=actor).json()["items"][0]["can_execute"] is False
    assert client.get(paths["visible_bug"]).json()["items"][0]["can_execute"] is True


def test_bug_validation_execution_uses_each_cases_project(client):
    first, second = _project(client), _project(client)
    iteration = _iteration(client, first, second)
    requirement = _requirement(client, first, iteration)
    user_id, actor = _worker(first, second)
    with SessionLocal() as db:
        member = db.query(ProjectMember).filter_by(project_id=second, user_id=user_id).one()
        member.role_id = role_id_for_capability(db, "tester")
        db.commit()
    for pid in (first, second):
        _post(client, "test-cases", project_id=pid, requirement_id=requirement, title=f"Case {pid}")
    bug = _post(client, "bugs", project_id=first, iteration_id=iteration, requirement_id=requirement, title="Regression")
    result = client.get(f"/api/v1/bugs/{bug['id']}/validation-context", headers=actor)
    assert result.status_code == 200, result.text
    assert result.json()["source"] == "requirement"
    assert {row["project_id"]: row["can_execute"] for row in result.json()["items"]} == {first: False, second: True}


def test_test_run_case_listing_only_returns_visible_active_plans(client):
    visible = _project(client)
    private = _project(client)
    _, actor = _worker(visible)
    cases_by_plan = {}
    for project_id in (visible, private):
        plan = _post(client, "test-runs", project_id=project_id, name="Plan")
        case = _post(client, "test-cases", project_id=project_id, title="Selected test case")
        selected = _post(client, f"test-runs/{plan['id']}/cases", test_case_ids=[case["id"]])
        cases_by_plan[plan["id"]] = selected[0]["id"]
    visible_plan, private_plan = cases_by_plan

    path = "/api/v1/test-run-cases"
    assert client.get(path, headers=ANONYMOUS).status_code == 401
    response = client.get(path, headers=actor)
    assert response.status_code == 200, response.text
    assert {row["id"] for row in response.json()} == {cases_by_plan[visible_plan]}
    response = client.get(path, headers=actor, params={"test_run_id": visible_plan})
    assert response.status_code == 200, response.text
    assert {row["id"] for row in response.json()} == {cases_by_plan[visible_plan]}
    assert client.get(path, headers=actor, params={"test_run_id": private_plan}).status_code == 403


@pytest.mark.parametrize("resource", ["requirements", "tasks"])
def test_iteration_candidates_check_explicit_projects_and_filter_descendants(client, resource):
    visible = _project(client)
    child = _project(client, parent_id=visible)
    private = _project(client)
    _, actor = _worker(visible)
    source = _iteration(client, visible)
    target = _iteration(client, visible)
    combined = _iteration(client, visible, private)
    visible_record = _post(client, resource, project_id=visible, iteration_id=source, title="Visible record")
    _post(client, resource, project_id=child, iteration_id=source, title="Private child record")

    path = f"/api/v1/iterations/{target}/available-{resource}"
    assert client.get(path, headers=ANONYMOUS).status_code == 401
    assert client.get(f"/api/v1/iterations/{combined}/available-{resource}", headers=actor).status_code == 403
    response = client.get(path, headers=actor)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [visible_record["id"]]


def test_task_write_checks_project_of_linked_requirement_and_target_scope(client):
    visible = _project(client)
    private = _project(client)
    iteration_id = _iteration(client, visible, private)
    private_requirement_id = _requirement(client, private, iteration_id)
    user_id, actor = _worker(visible)
    task = _post(client, "tasks", project_id=visible, iteration_id=iteration_id, title="Task", owner_id=user_id)

    created = client.post("/api/v1/tasks", headers=actor, json={
        "project_id": visible, "requirement_id": private_requirement_id, "title": "Linked task",
    })
    assert created.status_code == 403, created.text
    task_path = f"/api/v1/tasks/{task['id']}"
    for changes in ({"project_id": private}, {"requirement_id": private_requirement_id}):
        response = client.patch(task_path, headers=actor, json=changes)
        assert response.status_code == 403, response.text
        assert client.get(task_path, headers=actor).json()["project_id"] == visible
    response = client.patch(task_path, headers=actor, json={"title": "Updated task"})
    assert response.status_code == 200, response.text


def test_iteration_detail_scopes_nested_projects_records_and_metrics(client):
    visible = _project(client)
    private = _project(client, parent_id=visible)
    iteration_id = _iteration(client, visible)
    visible_requirement = _requirement(client, visible, iteration_id)
    private_requirement = _requirement(client, private, iteration_id)
    _post(client, "test-cases", project_id=private, requirement_id=visible_requirement, title="Private child case")
    _, actor = _worker(visible)
    path = f"/api/v1/iterations/{iteration_id}/detail"

    response = client.get(path, headers=actor)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [item["id"] for item in payload["requirements"]] == [visible_requirement]
    assert payload["scoped_project_ids"] == [visible]
    assert payload["projects"][0]["children"] == []
    assert payload["test_cases"] == []
    assert payload["metrics"]["requirement_total"] == 1
    assert payload["metrics"]["covered_requirement_total"] == 0

    admin_detail = client.get(path).json()
    assert {item["id"] for item in admin_detail["requirements"]} == {visible_requirement, private_requirement}
    assert admin_detail["projects"][0]["children"][0]["id"] == private
    assert len(admin_detail["test_cases"]) == 1


def test_case_bug_creation_checks_project_inherited_from_requirement(client):
    visible = _project(client)
    private = _project(client)
    iteration_id = _iteration(client, visible, private)
    private_requirement = _requirement(client, private, iteration_id)
    case = _post(client, "test-cases", project_id=visible, requirement_id=private_requirement, title="Test")
    _post(client, f"test-cases/{case['id']}/executions", steps_result_json=[{"result": "failed"}])
    user_id, actor = _worker(visible)
    _set_tester_role(visible, user_id)

    response = client.post(f"/api/v1/test-cases/{case['id']}/bugs", headers=actor, json={"title": "Defect"})
    assert response.status_code == 403, response.text


def _set_tester_role(project_id, user_id):
    with SessionLocal() as db:
        role_id = role_id_for_capability(db, "tester")
        assert role_id is not None
        member = db.query(ProjectMember).filter_by(project_id=project_id, user_id=user_id).one()
        member.role_id = role_id
        db.commit()


@pytest.mark.parametrize("resource, id_key", [
    ("requirements", "requirement_ids"), ("tasks", "task_ids"), ("bugs", "bug_ids"),
])
def test_iteration_link_mutations_return_only_visible_items(client, resource, id_key):
    visible = _project(client)
    hidden = _project(client, parent_id=visible)
    actor_id, actor = _worker(visible)
    source, target = _iteration(client, visible), _iteration(client, visible)
    for iteration_id in (source, target):
        response = client.patch(f"/api/v1/iterations/{iteration_id}", json={"owner_id": actor_id})
        assert response.status_code == 200, response.text
    exposed_item = _post(client, resource, project_id=visible, iteration_id=source, title="Visible item")
    hidden_item = _post(client, resource, project_id=hidden, iteration_id=target, title="Hidden item")
    path = f"/api/v1/iterations/{target}/{resource}"
    response = client.post(path, headers=actor, json={id_key: [exposed_item["id"]]})
    assert response.status_code == 200, response.text
    assert {row["id"] for row in response.json()} == {exposed_item["id"]}
    assert client.post(path, headers=actor, json={id_key: [hidden_item["id"]]}).status_code == 403
    if resource != "bugs":
        assert client.delete(f"{path}/{hidden_item['id']}", headers=actor).status_code == 403
        assert client.delete(f"{path}/{exposed_item['id']}", headers=actor).status_code == 204


def test_iteration_defer_defaults_to_visible_records(client):
    visible = _project(client)
    hidden = _project(client, parent_id=visible)
    actor_id, actor = _worker(visible)
    source, target = _iteration(client, visible), _iteration(client, visible)
    for iteration_id in (source, target):
        response = client.patch(f"/api/v1/iterations/{iteration_id}", json={"owner_id": actor_id})
        assert response.status_code == 200, response.text
    visible_item = _requirement(client, visible, source)
    hidden_item = _requirement(client, hidden, source)
    path = f"/api/v1/iterations/{source}/defer-work-items"

    denied = client.post(path, headers=actor, json={"target_iteration_id": target, "requirement_ids": [hidden_item]})
    assert denied.status_code == 403, denied.text
    allowed = client.post(path, headers=actor, json={"target_iteration_id": target})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json() == {"moved_requirement_ids": [visible_item], "moved_task_ids": []}
    assert client.get(f"/api/v1/requirements/{hidden_item}").json()["iteration_id"] == source
