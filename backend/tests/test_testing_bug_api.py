from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.models.test_run import TestRun as RunModel
from app.models.project_member import ProjectMember
from app.models.role import Role


def _add_project_tester(project_id: int, user_id: int) -> None:
    with SessionLocal() as db:
        role_id = db.query(Role.id).filter(Role.enabled.is_(True)).first()[0]
        db.add(ProjectMember(project_id=project_id, user_id=user_id, role_id=role_id))
        db.commit()


@pytest.fixture(autouse=True)
def _real_iteration_defaults(client: TestClient):
    client.enable_real_iteration_defaults()


def _create_project(client: TestClient) -> int:
    response = client.post("/api/v1/projects", json={"name": f"Testing Project {uuid4().hex[:8]}"})
    assert response.status_code == 200
    return response.json()["id"]


def _create_requirement(client: TestClient, project_id: int, owner_id: int = 1) -> int:
    iteration = client.post(
        "/api/v1/iterations",
        json={"project_ids": [project_id], "name": f"Testing Iteration {uuid4().hex[:8]}"},
    )
    assert iteration.status_code == 200, iteration.text
    iteration_id = iteration.json()["id"]
    response = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "iteration_id": iteration_id, "title": f"Testing Requirement {uuid4().hex[:8]}", "owner_id": owner_id},
    )
    assert response.status_code == 200
    return response.json()["id"]


def test_test_case_crud_uses_prd_fields(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id)

    created = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "requirement_id": requirement_id,
            "title": "Login failure prompt",
            "case_type": "functional",
            "test_scope": "functional_test",
            "priority": "high",
            "steps_json": [{"step": "input wrong password", "expected": "show login failure"}],
            "steps_content": "<p><strong>输入错误密码</strong></p>",
            "expected_result": "show login failure",
        },
    )
    assert created.status_code == 200
    case_id = created.json()["id"]
    assert created.json()["requirement_id"] == requirement_id
    assert created.json()["test_scope"] == "functional_test"
    assert created.json()["steps_json"] == [{"step": "input wrong password", "expected": "show login failure"}]
    assert created.json()["steps_content"] == "<p><strong>输入错误密码</strong></p>"
    assert "status" not in created.json()

    updated = client.patch(f"/api/v1/test-cases/{case_id}", json={"expected_result": "show login failure and retry"})
    assert updated.status_code == 200
    assert updated.json()["expected_result"] == "show login failure and retry"
    assert updated.json()["steps_json"] == [{"step": "input wrong password", "expected": "show login failure"}]
    assert updated.json()["steps_content"] == "<p><strong>输入错误密码</strong></p>"
    assert "status" not in updated.json()
    assert client.delete(f"/api/v1/test-cases/{case_id}").status_code == 204


def test_test_case_rich_text_fields_accept_content_larger_than_mysql_text(client: TestClient):
    project_id = _create_project(client)
    large_html = f'<p><img src="data:image/png;base64,{"A" * 70000}"></p>'
    created = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "title": "Large pasted screenshots",
            "precondition": large_html,
            "steps_content": large_html,
            "expected_result": large_html,
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["precondition"] == large_html
    assert created.json()["steps_content"] == large_html
    assert created.json()["expected_result"] == large_html


def test_test_run_selects_cases_and_records_execution_result(client: TestClient):
    project_id = _create_project(client)
    _add_project_tester(project_id, 1)
    case = client.post("/api/v1/test-cases", json={"project_id": project_id, "title": "Create project succeeds"})
    assert case.status_code == 200
    run = client.post("/api/v1/test-runs", json={"project_id": project_id, "name": "MVP regression"})
    assert run.status_code == 200
    selected = client.post(f"/api/v1/test-runs/{run.json()['id']}/cases", json={"test_case_ids": [case.json()["id"]], "tester_id": 1})
    assert selected.status_code == 200
    run_case = selected.json()[0]

    executed = client.patch(f"/api/v1/test-run-cases/{run_case['id']}", json={"result": "failed", "remark": "button has no response"})

    assert executed.status_code == 200
    assert executed.json()["result"] == "failed"
    assert any(item["id"] == run_case["id"] for item in client.get("/api/v1/test-run-cases").json())


def test_test_run_rejects_cases_outside_its_project_or_missing(client: TestClient):
    project_id = _create_project(client)
    other_project_id = _create_project(client)
    run = client.post("/api/v1/test-runs", json={"project_id": project_id, "name": "Scoped run"})
    other_case = client.post("/api/v1/test-cases", json={"project_id": other_project_id, "title": "Other project case"})
    deleted_case = client.post("/api/v1/test-cases", json={"project_id": project_id, "title": "Deleted case"})
    assert client.delete(f"/api/v1/test-cases/{deleted_case.json()['id']}").status_code == 204

    for case_id, expected_status in ((other_case.json()["id"], 400), (deleted_case.json()["id"], 404), (999999999, 404)):
        response = client.post(f"/api/v1/test-runs/{run.json()['id']}/cases", json={"test_case_ids": [case_id]})
        assert response.status_code == expected_status, response.text


def test_test_run_with_historical_iteration_scope_violation_rejects_case_selection(client: TestClient):
    scoped_project_id = _create_project(client)
    out_of_scope_project_id = _create_project(client)
    iteration = client.post(
        "/api/v1/iterations",
        json={"project_ids": [scoped_project_id], "name": f"Scoped iteration {uuid4().hex[:8]}"},
    )
    assert iteration.status_code == 200
    out_of_scope_case = client.post(
        "/api/v1/test-cases",
        json={"project_id": out_of_scope_project_id, "title": "Out of scope historical case"},
    )
    assert out_of_scope_case.status_code == 200

    db = SessionLocal()
    try:
        historical_run = RunModel(
            project_id=out_of_scope_project_id,
            iteration_id=iteration.json()["id"],
            name="Historical scope violation",
        )
        db.add(historical_run)
        db.commit()
        db.refresh(historical_run)
        test_run_id = historical_run.id
    finally:
        db.close()

    response = client.post(
        f"/api/v1/test-runs/{test_run_id}/cases",
        json={"test_case_ids": [out_of_scope_case.json()["id"]]},
    )

    assert response.status_code == 400, response.text


def test_failed_test_result_can_create_bug_with_requirement_owner(client: TestClient):
    project_id = _create_project(client)
    _add_project_tester(project_id, 1)
    requirement_id = _create_requirement(client, project_id, owner_id=1)
    case = client.post(
        "/api/v1/test-cases",
        json={"project_id": project_id, "requirement_id": requirement_id, "title": "Submit form fails"},
    )
    run = client.post("/api/v1/test-runs", json={"project_id": project_id, "name": "Form regression"})
    selected = client.post(
        f"/api/v1/test-runs/{run.json()['id']}/cases",
        json={"test_case_ids": [case.json()["id"]], "tester_id": 1},
    ).json()[0]
    client.patch(f"/api/v1/test-run-cases/{selected['id']}", json={"result": "failed"})

    bug = client.post(
        f"/api/v1/test-run-cases/{selected['id']}/bugs",
        json={"title": "Submit form fails", "actual_result": "API returns 500"},
    )

    assert bug.status_code == 200
    data = bug.json()
    assert data["project_id"] == project_id
    assert data["requirement_id"] == requirement_id
    assert data["test_case_id"] == case.json()["id"]
    assert data["test_run_id"] == run.json()["id"]
    assert data["iteration_id"] is not None
    assert data["owner_id"] == 1
    assert data["status_name"] == "待处理"
