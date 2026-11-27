from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.models.bug import Bug
from app.models.iteration import Iteration
from app.models import test_case as test_case_models
from app.models.work_item_iteration_history import WorkItemIterationHistory
from app.models.workflow_definition import WorkflowDefinition, WorkflowState


@pytest.fixture(autouse=True)
def _real_iteration_defaults(client: TestClient):
    client.enable_real_iteration_defaults()


def _create_project(client: TestClient) -> int:
    response = client.post("/api/v1/projects", json={"name": f"Project-{uuid4().hex[:8]}"})
    assert response.status_code == 200
    return response.json()["id"]


def _create_requirement(client: TestClient, project_id: int, owner_id: int = 1) -> int:
    response = client.post(
        "/api/v1/requirements",
        json={"project_id": project_id, "title": f"Requirement-{uuid4().hex[:8]}", "owner_id": owner_id},
    )
    assert response.status_code == 200
    return response.json()["id"]


def _create_test_case(client: TestClient, project_id: int) -> int:
    response = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "title": "Execute login case",
            "case_type": "functional",
            "test_scope": "functional_test",
            "priority": "high",
            "steps_json": [
                {"step": "open login page", "expected": "login page visible"},
                {"step": "submit wrong password", "expected": "error message visible"},
            ],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "priority" not in data
    return data["id"]


def _create_test_case_for_requirement(client: TestClient, project_id: int, requirement_id: int, title: str | None = None) -> int:
    response = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "requirement_id": requirement_id,
            "title": title or f"Requirement case-{uuid4().hex[:8]}",
            "steps_json": [{"step": "verify requirement", "expected": "works"}],
        },
    )
    assert response.status_code == 200
    return response.json()["id"]


def test_test_case_execution_records_history_and_latest_result(client: TestClient):
    project_id = _create_project(client)
    case_id = _create_test_case(client, project_id)

    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={
            "executor_id": 1,
            "execute_time": "2026-06-11T22:30:00",
            "steps_result_json": [
                {"step": "open login page", "expected": "login page visible", "result": "passed", "actual": "page loaded"},
                {"step": "submit wrong password", "expected": "error message visible", "result": "blocked", "actual": "test account locked"},
            ],
        },
    )

    assert executed.status_code == 200
    assert executed.json()["result"] == "blocked"
    case = next(item for item in client.get("/api/v1/test-cases").json() if item["id"] == case_id)
    assert case["last_execute_time"] == "2026-06-11T22:30:00"
    assert case["last_execute_result"] == "blocked"
    history = client.get(f"/api/v1/test-cases/{case_id}/executions")
    assert history.status_code == 200
    assert history.json()[0]["steps_result_json"][1]["actual"] == "test account locked"


@pytest.mark.parametrize("include_result_payload", [False, True])
def test_test_case_bug_preserves_screenshot_actual_result_and_large_evidence(client: TestClient, include_result_payload):
    project_id = _create_project(client)
    iteration = client.post("/api/v1/iterations", json={"project_ids": [project_id], "name": f"Evidence-{uuid4().hex[:8]}"})
    assert iteration.status_code == 200, iteration.text
    expected_html = '<span style="color: rgb(48, 49, 51)">显示批量删除按钮</span>'
    case = client.post("/api/v1/test-cases", json={
        "project_id": project_id, "iteration_id": iteration.json()["id"], "title": "Screenshot evidence",
        "steps_content": "<p>勾选多个需求</p>", "expected_result": expected_html,
    })
    assert case.status_code == 200, case.text
    case_id = case.json()["id"]
    actual_html = '<p>按钮未显示</p><img src="data:image/png;base64,' + 'A' * 90000 + '">'
    execution = client.post(f"/api/v1/test-cases/{case_id}/executions", json={"steps_result_json": [{
        "step": "<p>勾选多个需求</p>", "expected": expected_html, "rich_content": True,
        "result": "failed", "actual": "按钮未显示", "actual_html": actual_html,
    }]})
    assert execution.status_code == 200, execution.text
    payload = {"title": "Bug with screenshot"}
    if include_result_payload:
        payload.update(actual_result=actual_html, expected_result=expected_html)
    response = client.post(f"/api/v1/test-cases/{case_id}/bugs", json=payload)
    assert response.status_code == 200, response.text
    bug = response.json()
    assert 'data:image/png;base64,' in bug["actual_result"]
    assert len(bug["actual_result"]) > 65535
    assert bug["expected_result"] == expected_html
    assert '&lt;p&gt;勾选多个需求' not in bug["reproduce_steps"]
    detail = client.get(f"/api/v1/bugs/{bug['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["actual_result"] == bug["actual_result"]
    updated = client.patch(f"/api/v1/bugs/{bug['id']}", json={"actual_result": '<p>更新说明</p>' + actual_html})
    assert updated.status_code == 200, updated.text
    assert 'data:image/png;base64,' in updated.json()["actual_result"]


def test_test_case_execution_result_failed_takes_precedence(client: TestClient):
    project_id = _create_project(client)
    case_id = _create_test_case(client, project_id)

    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [
            {"step": "step 1", "expected": "ok", "result": "blocked", "actual": "blocked"},
            {"step": "step 2", "expected": "ok", "result": "failed", "actual": "wrong result"},
        ]},
    )

    assert executed.status_code == 200
    assert executed.json()["result"] == "failed"


def test_test_case_execution_result_all_ignored(client: TestClient):
    project_id = _create_project(client)
    case_id = _create_test_case(client, project_id)

    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "step 1", "expected": "ok", "result": "ignored", "actual": ""}]},
    )

    assert executed.status_code == 200
    assert executed.json()["result"] == "ignored"


def test_failed_case_bug_creation_succeeds_after_duplicate_bug_workflow_is_disabled(client: TestClient):
    config = client.post(
        "/api/v1/assignee-rule-configs",
        json={"name": f"Bug workflow repair {uuid4().hex[:8]}"},
    )
    assert config.status_code == 201, config.text
    config_id = config.json()["id"]
    definitions = client.get(
        f"/api/v1/workflow-definitions?scope_type=assignee_rule_config&scope_id={config_id}"
    ).json()
    by_type = {item["object_type"]: item for item in definitions}
    for object_type in by_type:
        applied = client.post(f"/api/v1/workflow-definitions/{by_type[object_type]['id']}/apply-template")
        assert applied.status_code == 200, applied.text
    enabled = client.post(f"/api/v1/assignee-rule-configs/{config_id}/enable")
    assert enabled.status_code == 200, enabled.text

    project = client.post(
        "/api/v1/projects",
        json={"name": f"Bug workflow repair project {uuid4().hex[:8]}", "assignee_rule_config_id": config_id},
    )
    assert project.status_code == 200, project.text
    case_id = _create_test_case(client, project.json()["id"])
    assert client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "submit", "expected": "success", "result": "failed", "actual": "500"}]},
    ).status_code == 200

    db = SessionLocal()
    try:
        duplicate = WorkflowDefinition(
            name="debug-def",
            object_type="bug",
            scope_type="assignee_rule_config",
            scope_id=config_id,
            enabled=True,
        )
        db.add(duplicate)
        db.commit()
        duplicate_id = duplicate.id
    finally:
        db.close()

    blocked = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Bug blocked by duplicate workflow"})

    assert blocked.status_code == 409
    assert "工作流方案" in blocked.json()["detail"]["message"]
    assert f"编号{duplicate_id}" in blocked.json()["detail"]["message"]

    db = SessionLocal()
    try:
        db.query(WorkflowDefinition).filter(WorkflowDefinition.id == duplicate_id).update({"enabled": False})
        db.commit()
    finally:
        db.close()

    created = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Bug created after repair"})

    assert created.status_code == 200, created.text
    assert created.json()["workflow_definition_id"] == by_type["bug"]["id"]


def test_failed_test_case_execution_creates_bug_with_case_iteration_and_can_edit_iteration(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id, owner_id=1)
    iteration = client.post("/api/v1/iterations", json={"project_ids": [project_id], "name": f"Iteration-{uuid4().hex[:8]}"})
    assert iteration.status_code == 200
    iteration_id = iteration.json()["id"]
    next_iteration = client.post("/api/v1/iterations", json={"project_ids": [project_id], "name": f"Next Iteration-{uuid4().hex[:8]}"})
    assert next_iteration.status_code == 200
    assert client.post(f"/api/v1/iterations/{iteration_id}/requirements", json={"requirement_ids": [requirement_id]}).status_code == 200
    case = client.post(
        "/api/v1/test-cases",
        json={
            "project_id": project_id,
            "iteration_id": iteration_id,
            "requirement_id": requirement_id,
            "title": "Submit order fails",
            "steps_json": [{"step": "submit order", "expected": "order created"}],
            "expected_result": "order created",
        },
    )
    assert case.status_code == 200
    case_id = case.json()["id"]
    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"executor_id": 1, "steps_result_json": [
            {"step": "submit order", "expected": "order created", "result": "failed", "actual": "HTTP 500"},
        ]},
    )
    assert executed.status_code == 200

    bug = client.post(
        f"/api/v1/test-cases/{case_id}/bugs",
        json={"title": "Submit order fails", "bug_type": "代码错误", "severity": "1", "priority": "2"},
    )

    assert bug.status_code == 200
    data = bug.json()
    assert data["iteration_id"] == iteration_id
    assert data["test_case_id"] == case_id
    assert data["owner_id"] == 1
    assert "submit order" in data["reproduce_steps"]
    assert "HTTP 500" in data["reproduce_steps"]
    db = SessionLocal()
    try:
        history = db.query(WorkItemIterationHistory).filter(
            WorkItemIterationHistory.object_type == "bug",
            WorkItemIterationHistory.object_id == data["id"],
        ).one()
        assert history.iteration_id == iteration_id
        assert history.enter_reason == "test_case_bug_created"
    finally:
        db.close()
    updated = client.patch(f"/api/v1/bugs/{data['id']}", json={"iteration_id": next_iteration.json()["id"]})
    assert updated.status_code == 200
    assert updated.json()["iteration_id"] == next_iteration.json()["id"]


def test_failed_test_case_bug_uses_requirement_iteration_when_case_has_no_direct_iteration(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id, owner_id=1)
    iteration = client.post("/api/v1/iterations", json={"project_ids": [project_id], "name": f"Requirement Iteration-{uuid4().hex[:8]}"})
    assert iteration.status_code == 200
    iteration_id = iteration.json()["id"]
    assert client.post(f"/api/v1/iterations/{iteration_id}/requirements", json={"requirement_ids": [requirement_id]}).status_code == 200
    case_id = _create_test_case_for_requirement(client, project_id, requirement_id, "Case inherits requirement iteration")
    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "submit form", "expected": "success", "result": "failed", "actual": "500"}]},
    )
    assert executed.status_code == 200

    bug = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Inherited iteration bug"})

    assert bug.status_code == 200
    assert bug.json()["iteration_id"] == iteration_id


def test_test_case_bug_rejects_terminal_or_out_of_scope_inherited_iteration(client: TestClient):
    project_id = _create_project(client)
    other_project_id = _create_project(client)
    case_id = _create_test_case(client, project_id)
    assert client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "x", "expected": "y", "result": "failed", "actual": "z"}]},
    ).status_code == 200
    other_iteration = client.post(
        "/api/v1/iterations",
        json={"project_ids": [other_project_id], "name": f"Out scope {uuid4().hex[:8]}"},
    ).json()
    db = SessionLocal()
    try:
        db.query(test_case_models.TestCase).filter(test_case_models.TestCase.id == case_id).update(
            {"iteration_id": other_iteration["id"]}
        )
        db.commit()
    finally:
        db.close()
    out_of_scope = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Out scope bug"})
    assert out_of_scope.status_code == 400, out_of_scope.text

    terminal_iteration = client.post(
        "/api/v1/iterations",
        json={"project_ids": [project_id], "name": f"Terminal {uuid4().hex[:8]}"},
    ).json()
    db = SessionLocal()
    try:
        db.query(test_case_models.TestCase).filter(test_case_models.TestCase.id == case_id).update(
            {"iteration_id": terminal_iteration["id"]}
        )
        iteration = db.query(Iteration).filter(Iteration.id == terminal_iteration["id"]).one()
        terminal_state = db.query(WorkflowState).filter(
            WorkflowState.definition_id == iteration.workflow_definition_id,
            WorkflowState.category == "terminal",
        ).first()
        iteration.current_state_id = terminal_state.id
        db.commit()
    finally:
        db.close()
    terminal = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Terminal bug"})
    assert terminal.status_code == 409
    assert terminal.json()["detail"]["code"] == "ITERATION_NOT_MUTABLE"


def test_passed_test_case_execution_cannot_create_bug(client: TestClient):
    project_id = _create_project(client)
    case_id = _create_test_case(client, project_id)
    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "step 1", "expected": "ok", "result": "passed", "actual": "ok"}]},
    )
    assert executed.status_code == 200

    bug = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Should not create"})

    assert bug.status_code == 400


def test_requirement_validation_cases_returns_cases_and_summary(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id)
    passed_case = _create_test_case_for_requirement(client, project_id, requirement_id, "Passed case")
    failed_case = _create_test_case_for_requirement(client, project_id, requirement_id, "Failed case")
    pending_case = _create_test_case_for_requirement(client, project_id, requirement_id, "Pending case")
    client.post(
        f"/api/v1/test-cases/{passed_case}/executions",
        json={"steps_result_json": [{"step": "verify", "expected": "ok", "result": "passed", "actual": "ok"}]},
    )
    client.post(
        f"/api/v1/test-cases/{failed_case}/executions",
        json={"steps_result_json": [{"step": "verify", "expected": "ok", "result": "failed", "actual": "bad"}]},
    )
    bug = client.post(f"/api/v1/test-cases/{failed_case}/bugs", json={"title": "Failed case bug"})
    assert bug.status_code == 200

    response = client.get(f"/api/v1/requirements/{requirement_id}/validation-cases")

    assert response.status_code == 200
    data = response.json()
    assert data["summary"] == {"total": 3, "passed": 1, "failed": 1, "blocked": 0, "ignored": 0, "pending": 1}
    rows = {item["id"]: item for item in data["items"]}
    assert rows[passed_case]["latest_result"] == "passed"
    assert rows[failed_case]["latest_result"] == "failed"
    assert rows[failed_case]["open_bug_count"] == 1
    assert rows[pending_case]["latest_result"] is None


def test_validation_case_open_bug_count_uses_current_state_category(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id)
    case_id = _create_test_case_for_requirement(client, project_id, requirement_id, "Terminal bug case")
    executed = client.post(
        f"/api/v1/test-cases/{case_id}/executions",
        json={"steps_result_json": [{"step": "verify", "expected": "ok", "result": "failed", "actual": "bad"}]},
    )
    assert executed.status_code == 200
    bug = client.post(
        f"/api/v1/test-cases/{case_id}/bugs",
        json={"title": "Terminal state bug"},
    ).json()

    db = SessionLocal()
    try:
        stored = db.query(Bug).filter(Bug.id == bug["id"]).first()
        terminal = WorkflowState(
            definition_id=stored.workflow_definition_id,
            status_name="已结束测试节点",
            category="terminal",
            enabled=True,
        )
        db.add(terminal)
        db.flush()
        stored.current_state_id = terminal.id
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/v1/requirements/{requirement_id}/validation-cases")

    assert response.status_code == 200
    listed = next(item for item in response.json()["items"] if item["id"] == case_id)
    assert listed["open_bug_count"] == 0


def test_bug_validation_context_prefers_source_case_or_requirement_cases(client: TestClient):
    project_id = _create_project(client)
    requirement_id = _create_requirement(client, project_id)
    case_a = _create_test_case_for_requirement(client, project_id, requirement_id, "Case A")
    case_b = _create_test_case_for_requirement(client, project_id, requirement_id, "Case B")
    direct_bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "requirement_id": requirement_id, "test_case_id": case_b, "title": "Direct case bug"},
    )
    assert direct_bug.status_code == 200

    direct_context = client.get(f"/api/v1/bugs/{direct_bug.json()['id']}/validation-context")
    requirement_bug = client.post(
        "/api/v1/bugs",
        json={"project_id": project_id, "requirement_id": requirement_id, "title": "Requirement bug"},
    )
    assert requirement_bug.status_code == 200
    requirement_context = client.get(f"/api/v1/bugs/{requirement_bug.json()['id']}/validation-context")

    assert direct_context.status_code == 200
    assert direct_context.json()["source"] == "test_case"
    assert [item["id"] for item in direct_context.json()["items"]] == [case_b]
    assert requirement_context.status_code == 200
    assert requirement_context.json()["source"] == "requirement"
    assert {item["id"] for item in requirement_context.json()["items"]} == {case_a, case_b}
