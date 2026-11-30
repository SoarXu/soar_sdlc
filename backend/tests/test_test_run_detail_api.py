from uuid import uuid4

import pytest

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.project_member import ProjectMember
from app.models.role import Role
from app.models.test_case import TestCase as CaseModel
from app.models.test_run import TestRun as RunModel
from app.models.user import User


def _post(client, path, payload):
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _user():
    with SessionLocal() as db:
        user = User(username=f"run-detail-{uuid4().hex[:12]}", full_name="Detail Tester", password_hash="unused", is_active=True)
        db.add(user)
        db.commit()
        return user.id, create_access_token(user.username)


def _run(client):
    user_id, token = _user()
    project = _post(client, "/api/v1/projects", {"name": f"Detail-{uuid4().hex[:8]}", "owner_id": user_id})
    with SessionLocal() as db:
        role_id = db.query(Role.id).filter(Role.enabled.is_(True)).first()[0]
        db.add(ProjectMember(project_id=project["id"], user_id=user_id, role_id=role_id))
        db.commit()
    run = _post(client, "/api/v1/test-runs", {
        "project_id": project["id"], "name": "Detail run", "test_owner_id": user_id, "remark": "Run notes",
    })
    return project, run, user_id, token


def test_test_run_detail_only_contains_selected_cases_and_run_results(client):
    project, run, user_id, _ = _run(client)
    cases = [_post(client, "/api/v1/test-cases", {
        "project_id": project["id"], "title": f"Selected case {index}", "case_type": "functional",
    }) for index in range(3)]
    selected = _post(client, f"/api/v1/test-runs/{run['id']}/cases", {
        "test_case_ids": [cases[0]["id"], cases[1]["id"]], "tester_id": user_id,
    })
    association = selected[0]
    response = client.patch(f"/api/v1/test-run-cases/{association['id']}", json={
        "result": "failed", "execute_time": "2026-11-27T12:30:00", "remark": "Run-specific result", "tester_id": user_id,
    })
    assert response.status_code == 200, response.text
    other = _post(client, "/api/v1/test-runs", {"project_id": project["id"], "name": "Other run"})
    _post(client, f"/api/v1/test-runs/{other['id']}/cases", {"test_case_ids": [cases[2]["id"]]})
    with SessionLocal() as db:
        db.get(CaseModel, association["test_case_id"]).last_execute_result = "passed"
        db.commit()

    response = client.get(f"/api/v1/test-runs/{run['id']}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == run["id"]
    assert data["project_name"] == project["name"]
    assert data["test_owner_name"] == "Detail Tester"
    assert data["remark"] == "Run notes"
    assert {item["test_case_id"] for item in data["cases"]} == {cases[0]["id"], cases[1]["id"]}
    assert [item["id"] for item in data["cases"]] == sorted([item["id"] for item in selected], reverse=True)
    assert all(item["tester_name"] == "Detail Tester" and item["test_case_available"] for item in data["cases"])
    executed = next(item for item in data["cases"] if item["id"] == association["id"])
    assert executed["title"].startswith("Selected case")
    assert executed["case_type"] == "functional"
    assert executed["result"] == "failed", "use the selected run's result, not the case's latest result"
    assert executed["execute_time"] == "2026-11-27T12:30:00"
    assert executed["remark"] == "Run-specific result"


def test_test_run_detail_empty_and_project_visibility(client):
    _, run, _, member_token = _run(client)
    outsider_id, outsider_token = _user()
    member_response = client.get(f"/api/v1/test-runs/{run['id']}", headers={"Authorization": f"Bearer {member_token}"})
    assert member_response.status_code == 200, member_response.text
    assert member_response.json()["cases"] == []
    outsider_response = client.get(f"/api/v1/test-runs/{run['id']}", headers={"Authorization": f"Bearer {outsider_token}"})
    assert outsider_response.status_code == 403, outsider_response.text
    anonymous = client.get(f"/api/v1/test-runs/{run['id']}", headers={"X-Test-No-Auth": "1"})
    assert anonymous.status_code == 401, anonymous.text


def test_test_run_detail_unknown_or_deleted_run(client):
    assert client.get("/api/v1/test-runs/9223372036854775807").status_code == 404
    _, run, _, _ = _run(client)
    with SessionLocal() as db:
        db.get(RunModel, run["id"]).deleted = 1
        db.commit()
    assert client.get(f"/api/v1/test-runs/{run['id']}").status_code == 404


@pytest.mark.parametrize("unavailable", ["deleted", "moved", "missing"])
def test_test_run_detail_retains_unavailable_associations_without_exposing_case_text(client, unavailable):
    project, run, _, _ = _run(client)
    case = _post(client, "/api/v1/test-cases", {"project_id": project["id"], "title": "Private case text"})
    _post(client, f"/api/v1/test-runs/{run['id']}/cases", {"test_case_ids": [case["id"]]})
    with SessionLocal() as db:
        stored = db.get(CaseModel, case["id"])
        if unavailable == "deleted":
            stored.deleted = 1
        elif unavailable == "moved":
            stored.project_id = -1
        else:
            db.delete(stored)
        db.commit()
    response = client.get(f"/api/v1/test-runs/{run['id']}")
    assert response.status_code == 200, response.text
    assert len(response.json()["cases"]) == 1
    item = response.json()["cases"][0]
    assert item["test_case_id"] == case["id"]
    assert item["test_case_available"] is False
    assert item["title"] is None
    assert item["case_type"] is None
