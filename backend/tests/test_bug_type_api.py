from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import create_access_token, get_password_hash
from app.db.session import SessionLocal
from app.models.project_member import ProjectMember
from app.models.role import RoleCapability
from app.models.user import User
from app.services.default_workflow_template_service import graph_for_object_type


EXPECTED_TYPE_KEYS = {
    "code_issue",
    "configuration_issue",
    "data_issue",
    "environment_issue",
    "requirement_issue",
    "design_as_intended",
    "duplicate_issue",
    "cannot_reproduce",
    "operation_issue",
}


def _create_user(full_name: str) -> tuple[int, str]:
    db = SessionLocal()
    try:
        user = User(
            username=f"bug.type.{uuid4().hex[:8]}",
            full_name=full_name,
            password_hash=get_password_hash("User123456"),
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.commit()
        return user.id, create_access_token(user.username)
    finally:
        db.close()


def _create_owned_bug(client: TestClient) -> tuple[dict, str]:
    project = client.post("/api/v1/projects", json={"name": f"Bug Type Project {uuid4().hex[:8]}"}).json()
    user_id, token = _create_user("Bug Type Handler")
    db = SessionLocal()
    try:
        role = db.query(RoleCapability).filter_by(capability="developer").one()
        db.add(ProjectMember(project_id=project["id"], user_id=user_id, role_id=role.role_id))
        db.commit()
    finally:
        db.close()
    bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project["id"], "title": f"Bug type {uuid4().hex[:8]}", "owner_id": user_id},
    ).json()
    return bug, token


def test_default_bug_type_dictionary_contains_prd_types(client: TestClient):
    response = client.get("/api/v1/bug-types")

    assert response.status_code == 200
    rows = response.json()
    assert {row["type_key"] for row in rows} == EXPECTED_TYPE_KEYS
    assert {row["default_target_status"] for row in rows} == {"fixing", "pending_verification"}
    assert next(row for row in rows if row["type_key"] == "code_issue")["is_real_bug"] is True
    assert next(row for row in rows if row["type_key"] == "design_as_intended")["is_real_bug"] is False
    assert next(row for row in rows if row["type_key"] == "environment_issue")["is_real_bug"] is None


def test_confirm_bug_type_action_uses_dictionary_options_and_records_metadata(client: TestClient):
    bug, token = _create_owned_bug(client)

    actions = client.get(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert actions.status_code == 200
    confirm = next(item for item in actions.json() if item["action_key"] == "confirm_bug_type")
    configured = next(item for item in graph_for_object_type("bug").transitions if item.action_key == "confirm_bug_type")
    assert configured.condition_config["route_dictionary"] == "bug_type"
    assert "routes" not in configured.condition_config
    field = next(item for item in confirm["form_config"]["fields"] if item["field"] == "bug_type")
    assert {item["value"] for item in field["options"]} == EXPECTED_TYPE_KEYS

    executed = client.post(
        f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
        json={"action_key": "confirm_bug_type", "payload": {"selected_values": {"bug_type": "code_issue"}}},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert executed.status_code == 200
    history = client.get(f"/api/v1/bugs/{bug['id']}/status-operations").json()
    assert history[-1]["selected_values"]["is_real_bug"] is True
    assert history[-1]["selected_values"]["direct_to_verification"] is False
    assert history[-1]["selected_values"]["classification_note"] is None
    assert history[-1]["selected_values"]["dictionary_default_target_state_id"] == executed.json()["default_target_state_id"]


def test_disabled_bug_type_is_hidden_and_rejected_by_runtime(client: TestClient):
    assert client.get("/api/v1/bug-types").status_code == 200
    db = SessionLocal()
    try:
        db.execute(text("update bug_types set enabled = 0 where type_key = 'cannot_reproduce'"))
        db.commit()
    finally:
        db.close()
    try:
        bug, token = _create_owned_bug(client)
        actions = client.get(
            f"/api/v1/workflow-runtime/bug/{bug['id']}/transitions",
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        confirm = next(item for item in actions if item["action_key"] == "confirm_bug_type")
        field = next(item for item in confirm["form_config"]["fields"] if item["field"] == "bug_type")
        assert "cannot_reproduce" not in {item["value"] for item in field["options"]}

        executed = client.post(
            f"/api/v1/workflow-runtime/bug/{bug['id']}/transition",
            json={"action_key": "confirm_bug_type", "payload": {"selected_values": {"bug_type": "cannot_reproduce"}}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert executed.status_code == 422
    finally:
        db = SessionLocal()
        try:
            db.execute(text("update bug_types set enabled = 1 where type_key = 'cannot_reproduce'"))
            db.commit()
        finally:
            db.close()


def test_direct_verification_requires_a_note_and_records_the_decision(client: TestClient):
    bug, token = _create_owned_bug(client)
    tester_id, tester_token = _create_user("Bug Verifier")
    with SessionLocal() as db:
        tester_role = db.query(RoleCapability).filter_by(capability="tester").one()
        db.add(ProjectMember(project_id=bug["project_id"], user_id=tester_id, role_id=tester_role.role_id))
        db.commit()
    headers = {"Authorization": f"Bearer {token}"}
    path = f"/api/v1/workflow-runtime/bug/{bug['id']}"
    history_url = f"/api/v1/bugs/{bug['id']}/status-operations"
    actions = client.get(f"{path}/transitions", headers=headers).json()
    action = next(row for row in actions if row["action_key"] == "confirm_bug_type")
    before = client.get(history_url, headers=headers).json()
    for value in (None, "   \n", "a" * 1001, ["not text"]):
        result = client.post(f"{path}/transition", headers=headers, json={
            "transition_id": action["transition_id"],
            "payload": {"bug_type": "environment_issue", "remark": value},
            "selected_values": {"direct_to_verification": False, "classification_note": "forged"},
        })
        assert result.status_code == 422, result.text
        assert "判定说明" in result.text
    assert client.get(history_url, headers=headers).json() == before
    assert client.get(f"/api/v1/bugs/{bug['id']}").json()["current_state_id"] == bug["current_state_id"]

    fields = action["form_config"]["fields"]
    assert [f["field"] for f in fields].count("remark") == 1
    choices = {o["value"]: o for o in next(f for f in fields if f["field"] == "bug_type")["options"]}
    verify_ids = action["form_config"]["verification_state_ids"]
    assert choices["environment_issue"]["target_state_id"] in verify_ids
    assert choices["code_issue"]["target_state_id"] not in verify_ids
    note = "已核对测试环境配置，修正后请重新验证。\n" + "复测步骤。" * 18
    result = client.post(f"{path}/transition", headers=headers, json={
        "transition_id": action["transition_id"],
        "payload": {"bug_type": "environment_issue", "remark": "  " + note + "  "},
        "selected_values": {"direct_to_verification": False, "classification_note": "forged"},
    })
    assert result.status_code == 200, result.text
    assert result.json()["current_state_id"] in verify_ids
    response = client.get(history_url, headers={"Authorization": f"Bearer {tester_token}"})
    assert response.status_code == 200
    history = response.json()
    assert len(history) == len(before) + 1
    record = history[-1]
    assert record["action"] == "confirm_bug_type"
    assert record["actor_name"] == "Bug Type Handler"
    assert record["from_state_name"] == "修复中" and record["to_state_name"] == "待验证"
    assert record["selected_values"]["bug_type_name"] == "环境问题"
    assert record["selected_values"]["direct_to_verification"] is True
    assert record["selected_values"]["classification_note"] == note
    assert record["selected_values"]["old_bug_type"] == bug["bug_type"]
