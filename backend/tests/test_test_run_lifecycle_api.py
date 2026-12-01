from uuid import uuid4

import pytest

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.test_case import TestCase as CaseModel
from app.models.test_run import TestRun as RunModel
from app.models.test_run import TestRunCase as RunCaseModel
from app.models.user import User


def _post(client, path, payload):
    response = client.post(f"/api/v1/{path}", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _setup(client, count=2):
    project = _post(client, "projects", {"name": f"Lifecycle-{uuid4().hex[:8]}"})
    run = _post(client, "test-runs", {"project_id": project["id"], "name": "Lifecycle run"})
    cases = [_post(client, "test-cases", {"project_id": project["id"], "title": f"Case {i}"}) for i in range(count)]
    selected = _post(client, f"test-runs/{run['id']}/cases", {"test_case_ids": [case["id"] for case in cases]}) if cases else []
    return run, cases, selected


def _detail(client, run):
    response = client.get(f"/api/v1/test-runs/{run['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def _execute(client, selected, result="passed"):
    response = client.patch(f"/api/v1/test-run-cases/{selected['id']}", json={"steps_result_json": [{"result": result}]})
    assert response.status_code == 200, response.text


def test_actual_times_are_server_owned_and_first_start_survives_reexecution(client):
    from datetime import datetime

    run, _, selected = _setup(client, 1)
    assert run["actual_started_at"] is None
    assert run["actual_completed_at"] is None
    for field in ["actual_started_at", "actual_completed_at"]:
        payload = {field: "2000-01-01T00:00:00"}
        assert client.patch(f"/api/v1/test-runs/{run['id']}", json=payload).status_code == 422
        assert client.post("/api/v1/test-runs", json={"project_id": run["project_id"], "name": "No override", **payload}).status_code == 422
    before = datetime.now().replace(microsecond=0)
    response = client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json={"result": "passed", "execute_time": "2000-01-01T00:00:00"})
    assert response.status_code == 200, response.text
    detail = _detail(client, run)
    start = detail["actual_started_at"]
    assert before <= datetime.fromisoformat(start) <= datetime.now()
    assert start == detail["lifecycle_history"][0]["create_time"]
    _execute(client, selected[0])
    assert _detail(client, run)["actual_started_at"] == start
    completed = _post(client, f"test-runs/{run['id']}/complete", {})
    detail = _detail(client, run)
    assert completed["actual_completed_at"] == detail["lifecycle_history"][0]["create_time"]
    assert completed["actual_completed_at"] is not None
    _post(client, f"test-runs/{run['id']}/reopen", {})
    detail = _detail(client, run)
    assert detail["actual_started_at"] == start
    assert detail["actual_completed_at"] is None
    assert detail["lifecycle_history"][1]["create_time"] == completed["actual_completed_at"]
    _execute(client, selected[0])
    assert _detail(client, run)["actual_started_at"] == start
    completed_again = _post(client, f"test-runs/{run['id']}/complete", {})
    assert completed_again["actual_completed_at"] == _detail(client, run)["lifecycle_history"][0]["create_time"]


def test_unsaved_or_invalid_execution_does_not_set_actual_times(client):
    run, _, selected = _setup(client, 1)
    assert client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json={"remark": "Metadata"}).status_code == 200
    assert client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json={"result": "invalid"}).status_code == 422
    assert client.post(f"/api/v1/test-runs/{run['id']}/complete", json={}).status_code == 409
    detail = _detail(client, run)
    assert detail["actual_started_at"] is None
    assert detail["actual_completed_at"] is None
    _execute(client, selected[0], "blocked")
    assert client.post(f"/api/v1/test-runs/{run['id']}/complete", json={}).status_code == 422
    assert _detail(client, run)["actual_completed_at"] is None


def test_creation_and_metadata_cannot_set_lifecycle_status(client):
    run, _, _ = _setup(client)
    assert run["status"] == "planning"
    for value in ["running", "finished", "nonsense"]:
        response = client.post("/api/v1/test-runs", json={"project_id": run["project_id"], "name": "Invalid", "status": value})
        assert response.status_code == 422, response.text
    for value in ["planning", "running", "finished", None]:
        response = client.patch(f"/api/v1/test-runs/{run['id']}", json={"status": value})
        assert response.status_code == 422, response.text
    assert _detail(client, run)["status"] == "planning"


def test_only_successful_execution_starts_run_and_never_auto_completes(client):
    run, _, selected = _setup(client)
    assert _detail(client, run)["status"] == "planning"
    response = client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json={"remark": "Assignment only"})
    assert response.status_code == 200
    assert _detail(client, run)["status"] == "planning"
    response = client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json={"steps_result_json": [{"result": "invalid"}]})
    assert response.status_code == 422
    assert _detail(client, run)["status"] == "planning"
    for item in selected:
        _execute(client, item)
        assert _detail(client, run)["status"] == "running"
    detail = _detail(client, run)
    assert detail["result_summary"]["passed"] == 2
    assert [event["action"] for event in detail["lifecycle_history"]] == ["start"]


def test_failed_cases_can_finish_and_reopen_preserves_execution_history(client):
    run, cases, selected = _setup(client)
    _execute(client, selected[0], "failed")
    _execute(client, selected[1], "ignored")
    complete = client.post(f"/api/v1/test-runs/{run['id']}/complete", json={})
    assert complete.status_code == 200, complete.text
    assert complete.json()["status"] == "finished"
    assert client.post(f"/api/v1/test-runs/{run['id']}/complete", json={}).status_code == 409
    assert client.post(f"/api/v1/test-runs/{run['id']}/reopen", json={}).status_code == 200
    detail = _detail(client, run)
    assert detail["status"] == "running"
    assert sorted(row["result"] for row in detail["cases"]) == ["failed", "ignored"]
    assert [event["action"] for event in detail["lifecycle_history"]] == ["reopen", "complete", "start"]
    assert detail["lifecycle_history"][1]["result_summary"]["failed"] == 1
    assert detail["lifecycle_history"][1]["actor_name"]
    history = client.get(f"/api/v1/test-cases/{cases[0]['id']}/executions").json()
    assert len(history) == 1
    _execute(client, selected[0])
    assert len(client.get(f"/api/v1/test-cases/{cases[0]['id']}/executions").json()) == 2


@pytest.mark.parametrize("second_result", [None, "blocked"])
def test_incomplete_finish_requires_confirmation_and_reason_saved_in_detail(client, second_result):
    run, _, selected = _setup(client)
    _execute(client, selected[0])
    if second_result:
        _execute(client, selected[1], second_result)
    for payload in [{}, {"confirm_incomplete": True}, {"confirm_incomplete": True, "reason": "  "}, {"reason": "Accepted risk"}]:
        response = client.post(f"/api/v1/test-runs/{run['id']}/complete", json=payload)
        assert response.status_code == 422, response.text
        assert _detail(client, run)["status"] == "running"
    response = client.post(f"/api/v1/test-runs/{run['id']}/complete", json={"confirm_incomplete": True, "reason": "  Accepted risk  "})
    assert response.status_code == 200, response.text
    assert _detail(client, run)["lifecycle_history"][0]["reason"] == "Accepted risk"


def test_unavailable_case_requires_explanation_even_with_saved_pass(client):
    run, cases, selected = _setup(client, 1)
    _execute(client, selected[0])
    with SessionLocal() as db:
        db.get(CaseModel, cases[0]["id"]).deleted = 1
        db.commit()
    assert _detail(client, run)["result_summary"]["unavailable"] == 1
    assert client.post(f"/api/v1/test-runs/{run['id']}/complete", json={}).status_code == 422


def test_finished_run_blocks_case_writes_until_reopened_but_allows_notes(client):
    run, cases, selected = _setup(client, 1)
    _execute(client, selected[0])
    _post(client, f"test-runs/{run['id']}/complete", {})
    assert client.post(f"/api/v1/test-runs/{run['id']}/cases", json={"test_case_ids": [cases[0]["id"]]}).status_code == 409
    for payload in [{"result": "passed"}, {"remark": "Changed result remark"}, {"result": "not_run"}]:
        response = client.patch(f"/api/v1/test-run-cases/{selected[0]['id']}", json=payload)
        assert response.status_code == 409, response.text
    assert client.patch(f"/api/v1/test-runs/{run['id']}", json={"name": "Renamed", "remark": "Notes"}).status_code == 200
    iteration = _post(client, "iterations", {"name": "Other iteration", "project_ids": [run["project_id"]]})
    assert client.patch(f"/api/v1/test-runs/{run['id']}", json={"iteration_id": iteration["id"]}).status_code == 409
    _post(client, f"test-runs/{run['id']}/reopen", {})
    assert client.post(f"/api/v1/test-runs/{run['id']}/cases", json={"test_case_ids": [cases[0]["id"]]}).status_code == 200


def test_empty_or_planning_run_cannot_finish_and_active_run_cannot_reopen(client):
    run, _, _ = _setup(client, 0)
    assert client.post(f"/api/v1/test-runs/{run['id']}/complete", json={"confirm_incomplete": True, "reason": "No cases"}).status_code == 409
    assert client.post(f"/api/v1/test-runs/{run['id']}/reopen", json={}).status_code == 409
    assert _detail(client, run)["status"] == "planning"


def test_lifecycle_endpoints_enforce_authentication_and_project_permissions(client):
    run, _, selected = _setup(client, 1)
    _execute(client, selected[0])
    with SessionLocal() as db:
        user = db.query(User).filter(User.username == "bob").one()
        token = create_access_token(user.username)
    for action in ["complete", "reopen"]:
        url = f"/api/v1/test-runs/{run['id']}/{action}"
        assert client.post(url, json={}, headers={"X-Test-No-Auth": "1"}).status_code == 401
        assert client.post(url, json={}, headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert _detail(client, run)["status"] == "running"


def test_completion_reads_current_results_after_waiting_for_an_execution(client):
    from app.services.test_run_service import complete_test_run
    from app.views.test_run_view import TestRunCompleteRequest as CompleteRequest

    run, _, selected = _setup(client, 1)
    with SessionLocal() as db:
        actor = db.query(User).filter(User.username == "shuwan.yang").one()
        # Establish the same earlier snapshot as a request's authentication/permission reads.
        assert db.get(RunCaseModel, selected[0]["id"]).result == "not_run"
        _execute(client, selected[0])
        completed = complete_test_run(db, run["id"], CompleteRequest(), actor.id)
        assert completed.status == "finished"
    assert _detail(client, run)["lifecycle_history"][0]["result_summary"]["passed"] == 1


def test_completion_includes_cases_added_after_its_permission_snapshot(client):
    from app.services.test_run_service import complete_test_run
    from app.views.test_run_view import TestRunCompleteRequest as CompleteRequest
    from fastapi import HTTPException

    run, _, selected = _setup(client, 1)
    _execute(client, selected[0])
    with SessionLocal() as db:
        actor = db.query(User).filter(User.username == "shuwan.yang").one()
        assert len(db.query(RunCaseModel).filter(RunCaseModel.test_run_id == run["id"]).all()) == 1
        case = _post(client, "test-cases", {"project_id": run["project_id"], "title": "Added during completion"})
        _post(client, f"test-runs/{run['id']}/cases", {"test_case_ids": [case["id"]]})
        with pytest.raises(HTTPException) as error:
            complete_test_run(db, run["id"], CompleteRequest(), actor.id)
        assert error.value.detail["code"] == "TEST_RUN_INCOMPLETE"
        db.rollback()
    assert _detail(client, run)["status"] == "running"
