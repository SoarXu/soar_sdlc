from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import create_access_token, get_password_hash
from app.db.session import SessionLocal
from app.models.bug import Bug
from app.models.business_component import BusinessComponent, BusinessComponentMember, BusinessComponentTransitionRoute, WorkItemComponent
from app.models.iteration import Iteration
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.role import RoleCapability
from app.models.user import User
from app.models.workflow_definition import WorkflowState, WorkflowTransition, WorkflowTransitionRole
from app.services.exception_center_service import list_exception_refs
from app.services.workflow_runtime_service import (
    _reactivation_handler_eligibility,
    _reactivation_handler_is_eligible,
)


def _create_project(client: TestClient) -> int:
    response = client.post("/api/v1/projects", json={"name": f"Bug API Project {uuid4().hex[:8]}"})
    assert response.status_code == 200
    return response.json()["id"]


def _create_user(role_key: str) -> tuple[int, str]:
    db = SessionLocal()
    try:
        username = f"bug_reactivate_{uuid4().hex[:8]}"
        user = User(
            username=username,
            full_name=username,
            password_hash=get_password_hash("User123456"),
            is_active=True,
            is_system_admin=role_key == "system_admin",
        )
        db.add(user)
        db.flush()
        db.commit()
        return user.id, create_access_token(username)
    finally:
        db.close()


def _add_member(project_id: int, user_id: int, project_role: str) -> None:
    db = SessionLocal()
    try:
        capability = {"product_owner": "product_manager", "project_member": "viewer"}.get(project_role, project_role)
        role_id = db.query(RoleCapability.role_id).filter(RoleCapability.capability == capability).scalar()
        assert role_id is not None, f"Missing role capability: {capability}"
        db.add(
            ProjectMember(
                project_id=project_id,
                user_id=user_id,
                role_id=role_id,
                is_workbench_participant=True,
            )
        )
        db.commit()
    finally:
        db.close()


def _create_iteration(client: TestClient, project_id: int, name: str, *, active: bool) -> int:
    iteration = client.post("/api/v1/iterations", json={"project_ids": [project_id], "name": name})
    assert iteration.status_code == 200
    iteration_id = iteration.json()["id"]
    if active:
        started = client.post(
            f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
            json={"action_key": "start"},
        )
        assert started.status_code == 200
    return iteration_id


def _set_bug_closed(bug_id: int) -> None:
    db = SessionLocal()
    try:
        bug = db.query(Bug).filter(Bug.id == bug_id).one()
        closed_state_id = db.query(WorkflowTransition.to_state_id).filter(
            WorkflowTransition.definition_id == bug.workflow_definition_id,
            WorkflowTransition.action_key.in_(("close", "void_close")),
        ).first()[0]
        bug.current_state_id = closed_state_id
        db.commit()
    finally:
        db.close()


def _create_bug(client: TestClient, **overrides) -> dict:
    payload = {
        "project_id": _create_project(client),
        "title": f"Bug API {uuid4().hex[:8]}",
    }
    payload.update(overrides)
    response = client.post("/api/v1/bugs", json=payload)
    assert response.status_code == 200
    assert response.json()["status_name"] in {"待处理", "待分派"}
    return response.json()


def test_bug_crud_keeps_status_changes_on_workflow_runtime(client: TestClient):
    bug = _create_bug(client)

    detail = client.get(f"/api/v1/bugs/{bug['id']}")
    updated = client.patch(f"/api/v1/bugs/{bug['id']}", json={"title": "Updated bug title", "status": "closed"})
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations")

    assert detail.status_code == 200
    assert updated.status_code == 422
    unchanged = client.get(f"/api/v1/bugs/{bug['id']}").json()
    assert unchanged["title"] == bug["title"]
    assert unchanged["status_name"] == bug["status_name"]
    assert history.status_code == 200


def test_legacy_bug_status_endpoints_are_removed(client: TestClient):
    bug = _create_bug(client)

    for path in [
        "start-fixing",
        "resolve",
        "verify-passed",
        "verify-failed",
        "suspend",
        "close",
        "activate",
    ]:
        response = client.post(f"/api/v1/bugs/{bug['id']}/{path}", json={})
        assert response.status_code == 404


@pytest.mark.parametrize("action_key", ["return_reopen", "verification_failed"])
def test_bug_reopen_actions_increment_persisted_count(client: TestClient, action_key: str):
    created = client.post("/api/v1/bugs", json={"project_id": _create_project(client), "title": "Reopen counter"})
    assert created.status_code == 200, created.text
    bug = created.json()
    for expected_count in (1, 2):
        with SessionLocal() as db:
            row = db.query(Bug).filter(Bug.id == bug["id"]).one()
            transition = db.query(WorkflowTransition).filter(
                WorkflowTransition.definition_id == row.workflow_definition_id,
                WorkflowTransition.action_key == action_key,
                WorkflowTransition.enabled.is_(True),
            ).one()
            row.current_state_id = transition.from_state_id
            row.owner_id = row.creator_id
            transition_id = transition.id
            db.commit()

        result = client.post(
            f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
            json={"action_key": action_key, "payload": {"reason": "Still reproducible"}},
        )
        assert result.status_code == 200, result.text
        detail = client.get(f"/api/v1/bugs/{bug['id']}")
        assert detail.status_code == 200
        assert detail.json()["reopen_count"] == expected_count
        with SessionLocal() as db:
            assert db.query(Bug.reopen_count).filter(Bug.id == bug["id"]).scalar() == expected_count
            assert not any(
                item["id"] == bug["id"] and item["exception_key"] == "missing_reactivation_audit"
                for item in list_exception_refs(db, {bug["project_id"]})
            )

        # Replaying an action from its destination state must not count again.
        replay = client.post(
            f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
            json={"transition_id": transition_id, "payload": {"reason": "Replay"}},
        )
        assert replay.status_code == 400, replay.text
        assert client.get(f"/api/v1/bugs/{bug['id']}").json()["reopen_count"] == expected_count


def test_bug_create_and_update_reject_closed_iteration(client: TestClient):
    project_id = _create_project(client)
    iteration = client.post(
        "/api/v1/iterations",
        json={"project_ids": [project_id], "name": f"Completed Iteration {uuid4().hex[:8]}"},
    )
    assert iteration.status_code == 200
    iteration_id = iteration.json()["id"]
    started = client.post(
        f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
        json={"action_key": "start"},
    )
    completed = client.post(
        f"/api/v1/workflow-runtime/iteration/{iteration_id}/transition",
        json={"action_key": "complete"},
    )
    assert started.status_code == 200
    assert completed.status_code == 200

    created_with_finished_iteration = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "iteration_id": iteration_id, "title": f"Bug {uuid4().hex[:8]}"},
    )
    bug = client.post("/api/v1/bugs", json={"project_id": project_id, "title": f"Bug {uuid4().hex[:8]}"})
    updated_with_finished_iteration = client.patch(
        f"/api/v1/bugs/{bug.json()['id']}",
        json={"iteration_id": iteration_id},
    )

    assert created_with_finished_iteration.status_code == 409
    assert created_with_finished_iteration.json()["detail"]["code"] == "ITERATION_NOT_MUTABLE"
    assert bug.status_code == 200
    assert updated_with_finished_iteration.status_code == 409
    assert updated_with_finished_iteration.json()["detail"]["code"] == "ITERATION_NOT_MUTABLE"


def test_bug_project_only_update_rejects_existing_iteration_scope_mismatch(client: TestClient):
    scoped_project_id = _create_project(client)
    other_project_id = _create_project(client)
    iteration_id = _create_iteration(client, scoped_project_id, "Scoped bug iteration", active=False)
    bug = _create_bug(client, project_id=scoped_project_id, iteration_id=iteration_id)

    updated = client.patch(f"/api/v1/bugs/{bug['id']}", json={"project_id": other_project_id})

    assert updated.status_code == 400
    assert client.get(f"/api/v1/bugs/{bug['id']}").json()["project_id"] == scoped_project_id


@pytest.mark.parametrize("select_handler", [True, False])
def test_closed_bug_reactivates_into_active_iteration_and_retains_eligible_handler(client: TestClient, select_handler: bool):
    reporter_id, reporter_token = _create_user("tester")
    handler_id, _ = _create_user("developer")
    project_id = _create_project(client)
    _add_member(project_id, reporter_id, "tester")
    _add_member(project_id, handler_id, "developer")
    source_iteration_id = _create_iteration(client, project_id, "Closed source iteration", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Active target iteration", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project_id,
            "iteration_id": source_iteration_id,
            "title": "Recurring bug",
            "owner_id": handler_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    completed = client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    )
    assert completed.status_code == 200
    db = SessionLocal()
    try:
        transition = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == bug["workflow_definition_id"],
            WorkflowTransition.action_key == "activate",
        ).one()
        transition.handler_rule = {**(transition.handler_rule or {}), "allow_unassigned": True}
        db.commit()
    finally:
        db.close()

    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    activate_action = next(item for item in actions if item["action_key"] == "activate")
    target_field = next(
        field for field in activate_action["form_config"]["fields"] if field["field"] == "target_iteration_id"
    )
    assert target_field["required"] is True
    assert {option["value"] for option in target_field["options"]} == {target_iteration_id}
    assert activate_action["form_config"]["allow_manual_owner"] is True
    assert activate_action["ui_config"]["allow_unassigned"] is True
    assert activate_action["ui_config"]["recommended_owner_id"] == handler_id
    assert activate_action["ui_config"]["resolved_default_owner_id"] == handler_id
    assert activate_action["ui_config"]["original_owner_unavailable_reason"] is None
    assert handler_id in activate_action["eligible_assignee_ids"]

    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            **({"next_owner_id": handler_id} if select_handler else {}),
            "payload": {
                "reason": "Issue reproduced",
                "target_iteration_id": target_iteration_id,
                "effective_time": "2026-01-01T09:00:00",
            },
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["id"] == bug["id"]
    assert reactivated.json()["owner_id"] == handler_id
    assert reactivated.json()["status_name"] == "修复中"
    assert reactivated.json()["operation_log_id"]
    audit_trail = reactivated.json()["audit_trail"]
    assert audit_trail["source_iteration_id"] == source_iteration_id
    assert audit_trail["target_iteration_id"] == target_iteration_id
    assert len(audit_trail["history_ids"]) == 2
    assert audit_trail["reopen_count"] == 1
    handler_routing = reactivated.json()["selected_values"]["handler_routing"]
    assert handler_routing["source_rule"] == "eligible_original_handler"
    assert handler_routing["manual_override"] is False
    assert handler_routing["resolved_default_owner_id"] == handler_id
    assert reactivated.json()["selected_values"]["recommended_owner_id"] == handler_id
    detail = client.get(f"/api/v1/bugs/{bug['id']}").json()
    assert detail["iteration_id"] == target_iteration_id
    assert detail["current_state_id"] == reactivated.json()["resolved_target_state_id"]
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    activation_logs = [row for row in history if row["action"] == "activate"]
    assert len(activation_logs) == 1
    assert activation_logs[0]["to_status"] == "修复中"
    assert activation_logs[0]["to_state_id"] == detail["current_state_id"]
    assert detail["reopen_count"] == 1
    assert [row["iteration_id"] for row in detail["iteration_history"]] == [source_iteration_id, target_iteration_id]
    assert detail["iteration_history"][0]["status_name_at_leave"] == "已关闭"
    source_detail = client.get(f"/api/v1/iterations/{source_iteration_id}/detail").json()
    assert source_detail["completion_snapshot"]["counts"]["bug"] == 1
    assert source_detail["completion_snapshot"]["items"]["bug"] == [{
        "id": bug["id"],
        "title": "Recurring bug",
        "state_id": source_detail["completion_snapshot"]["items"]["bug"][0]["state_id"],
        "status_name": "已关闭",
        "owner_id": handler_id,
    }]
    historical_bug = next(item for item in source_detail["historical_bugs"] if item["id"] == bug["id"])
    assert historical_bug["status_name_at_leave"] == "已关闭"
    assert historical_bug["current_iteration_id"] == target_iteration_id
    assert historical_bug["leave_reason"] == "reactivated"

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                "select iteration_id, enter_reason, leave_reason, left_at, operation_log_id "
                "from work_item_iteration_history where object_type = 'bug' and object_id = :object_id "
                "order by id"
            ),
            {"object_id": bug["id"]},
        ).all()
        assert [row.iteration_id for row in rows] == [source_iteration_id, target_iteration_id]
        assert rows[0].leave_reason == "reactivated"
        assert rows[0].left_at is not None
        assert rows[1].enter_reason == "reactivated"
        assert rows[1].left_at is None
        assert rows[0].operation_log_id is not None
        assert rows[1].operation_log_id == rows[0].operation_log_id
        refs = list_exception_refs(db, {project_id})
        assert not any(
            item["id"] == bug["id"] and item["exception_key"] == "terminal_iteration_snapshot_mismatch"
            for item in refs
        )
    finally:
        db.close()


def test_closed_bug_reactivates_into_maintenance_component(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    source_project_id = _create_project(client)
    maintenance_project_id = _create_project(client)
    for project_id in (source_project_id, maintenance_project_id):
        _add_member(project_id, reporter_id, "tester")
    source_iteration_id = _create_iteration(client, source_project_id, "Historical bug iteration", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": source_project_id,
            "iteration_id": source_iteration_id,
            "title": "Historical maintenance bug",
            "owner_id": reporter_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition", json={"action_key": "complete"}).status_code == 200

    db = SessionLocal()
    try:
        project = db.query(Project).filter(Project.id == source_project_id).one()
        terminal_state_id = db.query(WorkflowTransition.to_state_id).filter(
            WorkflowTransition.definition_id == project.workflow_definition_id,
            WorkflowTransition.action_key == "close",
        ).first()[0]
        project.current_state_id = terminal_state_id
        db.commit()
    finally:
        db.close()

    component = client.post(
        f"/api/v1/projects/{maintenance_project_id}/business-components/from-project",
        json={"source_project_id": source_project_id, "name": "Historical maintenance"},
    ).json()
    target_iteration_id = _create_iteration(client, maintenance_project_id, "Maintenance iteration", active=True)
    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    activate = next(action for action in actions if action["action_key"] == "activate")
    component_field = next(field for field in activate["form_config"]["fields"] if field["field"] == "maintenance_component_id")
    assert [option["value"] for option in component_field["options"]] == [component["id"]]

    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            "next_owner_id": reporter_id,
            "payload": {
                "reason": "Reproduced during maintenance",
                "maintenance_component_id": component["id"],
                "target_iteration_id": target_iteration_id,
            },
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["selected_values"].get("target_project_id") == maintenance_project_id
    assert reactivated.json()["status_name"] == "修复中"
    detail = client.get(f"/api/v1/bugs/{bug['id']}").json()
    assert detail["project_id"] == maintenance_project_id
    assert detail["iteration_id"] == target_iteration_id
    assert detail["primary_component"]["id"] == component["id"]
    assert detail["current_state_id"] == reactivated.json()["resolved_target_state_id"]
    assert reactivated.json()["selected_values"]["source_project_id"] == source_project_id
    assert reactivated.json()["selected_values"]["target_project_id"] == maintenance_project_id


def test_closed_bug_reactivation_accepts_legacy_iteration_id_alias(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    project_id = _create_project(client)
    _add_member(project_id, reporter_id, "tester")
    source_iteration_id = _create_iteration(client, project_id, "Legacy bug source", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Legacy bug target", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project_id,
            "iteration_id": source_iteration_id,
            "title": "Legacy reactivation bug",
            "owner_id": reporter_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    ).status_code == 200
    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "activate", "payload": {"reason": "Legacy target", "iteration_id": target_iteration_id}},
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["selected_values"]["target_iteration_id"] == target_iteration_id
    assert client.get(f"/api/v1/bugs/{bug['id']}").json()["iteration_id"] == target_iteration_id


@pytest.mark.parametrize("invalid_target", [True, 1.5])
def test_bug_reactivation_rejects_invalid_legacy_iteration_id(client: TestClient, invalid_target):
    reporter_id, reporter_token = _create_user("developer")
    project_id = _create_project(client)
    _add_member(project_id, reporter_id, "developer")
    source_iteration_id = _create_iteration(client, project_id, "Invalid bug source", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "iteration_id": source_iteration_id, "title": "Invalid target bug", "owner_id": reporter_id},
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    ).status_code == 200

    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "activate", "payload": {"reason": "Invalid target", "iteration_id": invalid_target}},
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 422
    assert reactivated.json()["detail"]["code"] == "INVALID_TARGET_ITERATION_ID"


@pytest.mark.parametrize("select_handler", [True, False])
def test_bug_activation_routes_using_final_handler_and_exposes_next_action(client: TestClient, select_handler: bool):
    project_id = _create_project(client)
    handler_id, handler_token = _create_user("developer")
    outsider_id, _ = _create_user("developer")
    inactive_id, _ = _create_user("developer")
    _add_member(project_id, handler_id, "developer")
    _add_member(project_id, inactive_id, "developer")
    iteration_id = _create_iteration(client, project_id, "Activation routing", active=True)
    created = client.post("/api/v1/bugs", json={
        "project_id": project_id, "iteration_id": iteration_id, "title": "Final activation handler",
    })
    assert created.status_code == 200, created.text
    bug = created.json()
    _set_bug_closed(bug["id"])
    with SessionLocal() as db:
        db.get(Bug, bug["id"]).owner_id = None
        db.query(User).filter(User.id == inactive_id).update({"is_active": False})
        transition = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == bug["workflow_definition_id"],
            WorkflowTransition.action_key == "activate",
        ).one()
        transition.handler_rule = {**(transition.handler_rule or {}), "allow_manual_owner": False}
        db.commit()
    actions = client.get(f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions").json()
    activate = next(row for row in actions if row["action_key"] == "activate")
    target_field = next(field for field in activate["form_config"]["fields"] if field["field"] == "target_iteration_id")
    assert target_field.get("default_value") == iteration_id
    assert {"label": "Activation routing", "value": iteration_id} in target_field["options"]
    assert handler_id in activate["eligible_assignee_ids"]
    assert outsider_id not in activate["eligible_assignee_ids"]
    assert inactive_id not in activate["eligible_assignee_ids"]
    for invalid_id in (outsider_id, inactive_id):
        rejected = client.post(
            f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
            json={"action_key": "activate", "next_owner_id": invalid_id, "payload": {"reason": "Invalid handler"}},
        )
        assert rejected.status_code == 422, rejected.text
    request = {"action_key": "activate", "payload": {"reason": "Reproduced", "target_iteration_id": target_field["default_value"]}}
    if select_handler:
        request["next_owner_id"] = handler_id
    result = client.post(f"/api/v1/workflow-runtime/bug/{bug['id']}/transition", json=request)
    assert result.status_code == 200, result.text
    data = result.json()
    with SessionLocal() as db:
        row = db.get(Bug, bug["id"])
        state = db.get(WorkflowState, row.current_state_id)
        assert state.state_role == ("active_work" if select_handler else "unassigned")
        assert row.owner_id == (handler_id if select_handler else None)
        assert row.reopen_count == 1
        assert row.current_state_id == data["resolved_target_state_id"]
    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {handler_token}"},
    ).json()
    action_keys = {row["action_key"] for row in actions}
    assert ("confirm_bug_type" if select_handler else "claim") in action_keys


def test_bug_activation_candidates_respect_component_manual_route(client: TestClient):
    project_id = _create_project(client)
    handler_id, _ = _create_user("developer")
    other_id, _ = _create_user("developer")
    for user_id in (handler_id, other_id):
        _add_member(project_id, user_id, "developer")
    bug = _create_bug(client, project_id=project_id)
    _set_bug_closed(bug["id"])
    with SessionLocal() as db:
        component = BusinessComponent(project_id=project_id, name="Restricted activation")
        db.add(component)
        db.flush()
        role_id = db.query(RoleCapability.role_id).filter(RoleCapability.capability == "developer").scalar()
        for user_id in (handler_id, other_id):
            db.add(BusinessComponentMember(component_id=component.id, user_id=user_id, role_id=role_id))
        db.add(WorkItemComponent(
            object_type="bug", object_id=bug["id"], component_id=component.id,
            relation_type="primary", component_name_snapshot=component.name,
        ))
        transition = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == bug["workflow_definition_id"], WorkflowTransition.action_key == "activate",
        ).one()
        db.add(BusinessComponentTransitionRoute(
            component_id=component.id, object_type="bug", transition_id=transition.id,
            eligible_member_mode="users", eligible_user_ids=str(handler_id), next_owner_mode="manual",
        ))
        db.commit()
    response = client.get(f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions")
    assert response.status_code == 200, response.text
    action = next(row for row in response.json() if row["action_key"] == "activate")
    assert handler_id in action["eligible_assignee_ids"]
    assert other_id not in action["eligible_assignee_ids"]


def test_bug_reactivation_drops_original_handler_who_is_not_a_project_member(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    former_handler_id, _ = _create_user("developer")
    project_id = _create_project(client)
    _add_member(project_id, reporter_id, "tester")
    source_iteration_id = _create_iteration(client, project_id, "Former handler source", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Former handler target", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project_id,
            "iteration_id": source_iteration_id,
            "title": "Bug owned by former member",
            "owner_id": former_handler_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    ).status_code == 200
    db = SessionLocal()
    try:
        transition = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == bug["workflow_definition_id"],
            WorkflowTransition.action_key == "activate",
        ).one()
        transition.handler_rule = {**(transition.handler_rule or {}), "allow_unassigned": False}
        db.commit()
    finally:
        db.close()

    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    activate_action = next(item for item in actions if item["action_key"] == "activate")
    assert activate_action["ui_config"]["original_owner_id"] == former_handler_id
    assert activate_action["ui_config"]["original_owner_eligible"] is False
    assert activate_action["ui_config"]["recommended_owner_id"] is None
    assert activate_action["ui_config"]["resolved_default_owner_id"] is None
    assert activate_action["ui_config"]["allow_unassigned"] is False
    assert activate_action["ui_config"]["original_owner_unavailable_reason"] == {
        "code": "OWNER_NOT_PROJECT_MEMBER",
        "message": "原处理人已离开当前项目",
    }

    blocked = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            "payload": {"reason": "Former handler left", "target_iteration_id": target_iteration_id},
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert blocked.status_code == 422
    assert blocked.json()["detail"]["code"] == "UNASSIGNED_NOT_ALLOWED"
    db = SessionLocal()
    try:
        transition = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == bug["workflow_definition_id"],
            WorkflowTransition.action_key == "activate",
        ).one()
        transition.handler_rule = {**(transition.handler_rule or {}), "allow_unassigned": True}
        db.commit()
    finally:
        db.close()
    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            "payload": {"reason": "Former handler left", "target_iteration_id": target_iteration_id},
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["owner_id"] is None
    selected_values = reactivated.json()["selected_values"]
    assert selected_values["recommended_owner_id"] is None
    assert selected_values["owner_unavailable_reason"]["code"] == "OWNER_NOT_PROJECT_MEMBER"
    handler_routing = selected_values["handler_routing"]
    assert handler_routing["resolved_default_owner_id"] is None
    assert handler_routing["final_owner_id"] is None
    assert handler_routing["manual_override"] is False
    assert handler_routing["manual_override_from_owner_id"] is None
    assert handler_routing["manual_override_to_owner_id"] is None
    db = SessionLocal()
    try:
        source_history = db.execute(
            text(
                "select owner_id_snapshot from work_item_iteration_history "
                "where object_type = 'bug' and object_id = :object_id and iteration_id = :iteration_id"
            ),
            {"object_id": bug["id"], "iteration_id": source_iteration_id},
        ).one()
        assert source_history.owner_id_snapshot == former_handler_id
    finally:
        db.close()


def test_bug_reactivation_audits_eligible_recommended_owner_manual_override(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    recommended_owner_id, _ = _create_user("developer")
    selected_owner_id, _ = _create_user("developer")
    project_id = _create_project(client)
    for user_id in (reporter_id, recommended_owner_id, selected_owner_id):
        _add_member(project_id, user_id, "tester" if user_id == reporter_id else "developer")
    source_iteration_id = _create_iteration(client, project_id, "Eligible override source", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Eligible override target", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project_id,
            "iteration_id": source_iteration_id,
            "title": "Eligible override audit",
            "owner_id": recommended_owner_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    ).status_code == 200

    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            "next_owner_id": selected_owner_id,
            "payload": {"reason": "Manual reassignment", "target_iteration_id": target_iteration_id},
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    selected_values = reactivated.json()["selected_values"]
    assert selected_values["recommended_owner_id"] == recommended_owner_id
    assert selected_values["owner_unavailable_reason"] is None
    routing = selected_values["handler_routing"]
    assert routing["resolved_default_owner_id"] == recommended_owner_id
    assert routing["final_owner_id"] == selected_owner_id
    assert routing["manual_override"] is True
    assert routing["manual_override_from_owner_id"] == recommended_owner_id
    assert routing["manual_override_to_owner_id"] == selected_owner_id


def test_bug_reactivation_audits_unavailable_original_owner_manual_override(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    inactive_owner_id, _ = _create_user("developer")
    selected_owner_id, _ = _create_user("developer")
    project_id = _create_project(client)
    for user_id in (reporter_id, inactive_owner_id, selected_owner_id):
        _add_member(project_id, user_id, "tester" if user_id == reporter_id else "developer")
    source_iteration_id = _create_iteration(client, project_id, "Unavailable override source", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Unavailable override target", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={
            "project_id": project_id,
            "iteration_id": source_iteration_id,
            "title": "Unavailable override audit",
            "owner_id": inactive_owner_id,
            "proposer": "External Reporter",
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(
        f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition",
        json={"action_key": "complete"},
    ).status_code == 200
    db = SessionLocal()
    try:
        db.query(User).filter(User.id == inactive_owner_id).update({"is_active": False})
        db.commit()
    finally:
        db.close()

    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    activate_action = next(item for item in actions if item["action_key"] == "activate")
    assert activate_action["ui_config"]["recommended_owner_id"] is None
    assert activate_action["ui_config"]["resolved_default_owner_id"] is None
    assert activate_action["ui_config"]["original_owner_unavailable_reason"] == {
        "code": "OWNER_INACTIVE",
        "message": "原处理人账号已停用",
    }

    reactivated = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={
            "action_key": "activate",
            "next_owner_id": selected_owner_id,
            "payload": {"reason": "Manual reassignment", "target_iteration_id": target_iteration_id},
        },
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert reactivated.status_code == 200, reactivated.text
    selected_values = reactivated.json()["selected_values"]
    assert selected_values["recommended_owner_id"] is None
    assert selected_values["owner_unavailable_reason"]["code"] == "OWNER_INACTIVE"
    routing = selected_values["handler_routing"]
    assert routing["resolved_default_owner_id"] is None
    assert routing["final_owner_id"] == selected_owner_id
    assert routing["manual_override"] is True
    assert routing["manual_override_from_owner_id"] is None
    assert routing["manual_override_to_owner_id"] == selected_owner_id


def test_bug_reactivation_rejects_tester_without_target_project_access(client: TestClient):
    reporter_id, reporter_token = _create_user("tester")
    project_id = _create_project(client)
    _add_member(project_id, reporter_id, "tester")
    source_iteration_id = _create_iteration(client, project_id, "Access source", active=True)
    target_iteration_id = _create_iteration(client, project_id, "Access target", active=True)
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "iteration_id": source_iteration_id, "title": "Former tester", "proposer": "External Reporter"},
        headers={"Authorization": f"Bearer {reporter_token}"},
    ).json()
    _set_bug_closed(bug["id"])
    assert client.post(f"/api/v1/workflow-runtime/iteration/{source_iteration_id}/transition", json={"action_key": "complete"}).status_code == 200
    db = SessionLocal()
    try:
        db.query(ProjectMember).filter(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == reporter_id,
        ).delete()
        db.commit()
    finally:
        db.close()

    denied = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "activate", "payload": {"reason": "No access", "target_iteration_id": target_iteration_id}},
        headers={"Authorization": f"Bearer {reporter_token}"},
    )

    assert denied.status_code == 403


def test_reactivation_handler_eligibility_uses_target_state_core_action_roles(client: TestClient):
    developer_id, _ = _create_user("developer")
    admin_id, _ = _create_user("system_admin")
    project_id = _create_project(client)
    _add_member(project_id, developer_id, "developer")
    _add_member(project_id, admin_id, "developer")
    bug = client.post("/api/v1/bugs", json={"project_id": project_id, "title": "Target role gate"}).json()
    db = SessionLocal()
    try:
        row = db.query(Bug).filter(Bug.id == bug["id"]).one()
        active_state_id = db.query(WorkflowState.id).filter(
            WorkflowState.definition_id == row.workflow_definition_id,
            WorkflowState.state_role == "active_work",
        ).scalar()
        assert active_state_id is not None
        transitions = db.query(WorkflowTransition).filter(
            WorkflowTransition.definition_id == row.workflow_definition_id,
            WorkflowTransition.from_state_id == active_state_id,
        )
        transition_rows = transitions.all()
        transition_ids = [transition.id for transition in transition_rows]
        original_roles = {
            transition.id: {
                "allowed_roles": transition.allowed_roles,
                "role_ids": [
                    role_id
                    for (role_id,) in db.query(WorkflowTransitionRole.role_id)
                    .filter(
                        WorkflowTransitionRole.transition_id == transition.id,
                        WorkflowTransitionRole.purpose == "allowed",
                    )
                    .order_by(WorkflowTransitionRole.sort_order.asc(), WorkflowTransitionRole.id.asc())
                    .all()
                ],
            }
            for transition in transition_rows
        }
        project_owner_role_id = db.query(RoleCapability.role_id).filter(
            RoleCapability.capability == "project_owner"
        ).scalar()
        assert project_owner_role_id is not None
        db.query(WorkflowTransitionRole).filter(
            WorkflowTransitionRole.transition_id.in_(transition_ids),
            WorkflowTransitionRole.purpose == "allowed",
        ).delete(synchronize_session=False)
        db.add_all(
            WorkflowTransitionRole(
                transition_id=transition_id,
                role_id=project_owner_role_id,
                purpose="allowed",
                sort_order=0,
            )
            for transition_id in transition_ids
        )
        db.query(WorkflowTransition).filter(WorkflowTransition.id.in_(transition_ids)).update(
            {"allowed_roles": ""}, synchronize_session=False
        )
        db.commit()

        assert _reactivation_handler_is_eligible(db, row, developer_id, active_state_id) is False
        eligible, reason = _reactivation_handler_eligibility(db, row, developer_id, active_state_id)
        assert eligible is False
        assert reason == {
            "code": "OWNER_ROLE_NOT_ELIGIBLE",
            "message": "原处理人角色不符合目标状态处理要求",
        }
        assert _reactivation_handler_is_eligible(db, row, admin_id, active_state_id) is True
        assert _reactivation_handler_eligibility(db, row, admin_id, active_state_id) == (True, None)
    finally:
        if "original_roles" in locals():
            transition_ids = list(original_roles)
            db.query(WorkflowTransitionRole).filter(
                WorkflowTransitionRole.transition_id.in_(transition_ids),
                WorkflowTransitionRole.purpose == "allowed",
            ).delete(synchronize_session=False)
            for transition_id, role_data in original_roles.items():
                db.query(WorkflowTransition).filter(WorkflowTransition.id == transition_id).update(
                    {"allowed_roles": role_data["allowed_roles"]}, synchronize_session=False
                )
                db.add_all(
                    WorkflowTransitionRole(
                        transition_id=transition_id,
                        role_id=role_id,
                        purpose="allowed",
                        sort_order=index,
                    )
                    for index, role_id in enumerate(role_data["role_ids"])
                )
            db.commit()
        db.close()


def test_reactivation_handler_eligibility_reports_deleted_owner(client: TestClient):
    deleted_owner_id, _ = _create_user("developer")
    project_id = _create_project(client)
    _add_member(project_id, deleted_owner_id, "developer")
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "title": "Deleted owner reason", "owner_id": deleted_owner_id},
    ).json()
    db = SessionLocal()
    try:
        db.query(User).filter(User.id == deleted_owner_id).update({"deleted": 1})
        db.commit()
        row = db.query(Bug).filter(Bug.id == bug["id"]).one()

        assert _reactivation_handler_eligibility(db, row, deleted_owner_id) == (
            False,
            {"code": "OWNER_DELETED", "message": "原处理人账号已删除"},
        )
    finally:
        db.close()
