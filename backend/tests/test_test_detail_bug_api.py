import pytest

from app.db.session import SessionLocal
from app.models.test_case import TestCase as CaseModel
from app.models.test_run import TestRun as RunModel
from test_test_run_execution_history_api import _case_and_run, _execute, _history, _post


@pytest.mark.parametrize("result", ["failed", "blocked"])
def test_run_bug_uses_own_last_saved_evidence_and_keeps_type(client, result):
    project_id, case_id, run_id, association_id = _case_and_run(client)
    screenshot = '<p>Actual evidence</p><img src="data:image/png;base64,AA==">'
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json={
        "execute_time": "2026-11-29T12:00:00", "steps_result_json": [{
            "step": "Own step", "expected": "Own expected", "result": result,
            "actual": "Actual evidence", "actual_html": screenshot,
        }],
    })
    assert response.status_code == 200, response.text
    source = _history(client, case_id)[0]
    # A different source is globally newest; it must not replace this run's evidence.
    _post(client, f"test-cases/{case_id}/executions", {"execute_time": "2026-11-30T12:00:00", "steps_result_json": [{"result": "passed", "actual": "Other run"}]})
    response = client.post(f"/api/v1/test-run-cases/{association_id}/bugs", json={
        "title": "Bug from run", "bug_type": "codeerror", "execution_id": source["id"],
    })
    assert response.status_code == 200, response.text
    bug = response.json()
    assert bug["test_run_id"] == run_id
    assert bug["test_case_id"] == case_id
    assert bug["project_id"] == project_id
    assert bug["bug_type"] == "codeerror"
    assert bug["actual_result"] == screenshot
    assert "Own step" in bug["reproduce_steps"]
    assert "Own expected" in bug["expected_result"]
    assert client.get(f"/api/v1/test-runs/{run_id}").json()["status"] == "running"


def test_run_bug_uses_last_save_even_if_execution_time_is_older_and_rejects_stale_dialog(client):
    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed", "2026-11-29T12:00:00", remark="Old failure")
    old = _history(client, case_id)[0]
    _execute(client, association_id, "failed", "2026-11-28T12:00:00", remark="New saved failure")
    stale = client.post(f"/api/v1/test-run-cases/{association_id}/bugs", json={"title": "Stale", "execution_id": old["id"]})
    assert stale.status_code == 409, stale.text
    bug = _post(client, f"test-run-cases/{association_id}/bugs", {"title": "Current"})
    assert bug["actual_result"] == "New saved failure"


def test_case_bug_rejects_snapshot_that_is_no_longer_global_latest(client):
    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    old = _history(client, case_id)[0]
    _execute(client, association_id, "failed", "2026-11-29T12:00:00", remark="Later failure")
    response = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Stale", "execution_id": old["id"]})
    assert response.status_code == 409, response.text


@pytest.mark.parametrize("context", ["deleted_case", "moved_case", "deleted_run"])
def test_run_bug_rejects_unavailable_context(client, context):
    _, case_id, run_id, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    with SessionLocal() as db:
        if context == "deleted_case":
            db.get(CaseModel, case_id).deleted = 1
        elif context == "moved_case":
            db.get(CaseModel, case_id).project_id = -1
        else:
            db.get(RunModel, run_id).deleted = 1
        db.commit()
    response = client.post(f"/api/v1/test-run-cases/{association_id}/bugs", json={"title": "Invalid context"})
    assert response.status_code in {400, 404}, response.text


@pytest.mark.parametrize("result", ["passed", "ignored", "not_run"])
def test_run_bug_rejects_non_problem_result(client, result):
    _, _, _, association_id = _case_and_run(client)
    _execute(client, association_id, result)
    response = client.post(f"/api/v1/test-run-cases/{association_id}/bugs", json={"title": "Not a problem"})
    assert response.status_code == 400, response.text


def test_completed_run_can_create_bug_without_reopening(client):
    _, _, run_id, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    _post(client, f"test-runs/{run_id}/complete", {})
    response = client.post(f"/api/v1/test-run-cases/{association_id}/bugs", json={"title": "Finished run failure"})
    assert response.status_code == 200, response.text
    assert client.get(f"/api/v1/test-runs/{run_id}").json()["status"] == "finished"


def test_case_detail_bug_permission_matches_backend_test_permission(client):
    from app.core.security import create_access_token
    from app.models.project_member import ProjectMember
    from app.models.role import RoleCapability
    from app.models.user import User

    project_id, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["can_manage"] is True
    with SessionLocal() as db:
        user = db.query(User).filter(User.username == "bob").one()
        role = db.query(RoleCapability).filter(RoleCapability.capability == "developer").one()
        db.add(ProjectMember(project_id=project_id, user_id=user.id, role_id=role.role_id))
        token = create_access_token(user.username)
        db.commit()
    headers = {"Authorization": f"Bearer {token}"}
    detail = client.get(f"/api/v1/test-cases/{case_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["can_manage"] is False
    assert client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Unauthorized"}, headers=headers).status_code == 403


@pytest.mark.parametrize("change, expected_status", [("deleted", 404), ("project", 409), ("requirement", 409), ("iteration", 409)])
def test_case_bug_rechecks_context_after_concurrent_change(client, monkeypatch, change, expected_status):
    from app.services import test_case_service

    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    original = test_case_service._ensure_iteration_can_accept_bug

    def change_after_validation(*args, **kwargs):
        original(*args, **kwargs)
        # Another transaction changes the case after this request read its context.
        with SessionLocal() as other:
            case = other.get(CaseModel, case_id)
            setattr(case, {"deleted": "deleted", "project": "project_id", "requirement": "requirement_id", "iteration": "iteration_id"}[change], 1 if change == "deleted" else -1)
            other.commit()

    monkeypatch.setattr(test_case_service, "_ensure_iteration_can_accept_bug", change_after_validation)
    response = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Changed context"})
    assert response.status_code == expected_status, response.text
