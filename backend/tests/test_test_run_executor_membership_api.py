from uuid import uuid4

import pytest

from app.db.session import SessionLocal
from app.models.project_member import ProjectMember
from app.models.role import Role
from app.models.user import User


@pytest.mark.parametrize("membership", ["member", "outsider", "other_project", "inactive", "deleted", "unassigned"])
def test_selected_case_executor_must_be_an_active_member_of_the_run_project(client, membership):
    project = client.post("/api/v1/projects", json={"name": f"Executor-{uuid4().hex[:8]}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    case = client.post("/api/v1/test-cases", json={"project_id": project_id, "title": "Executor membership"})
    run = client.post("/api/v1/test-runs", json={"project_id": project_id, "name": "Project execution"})
    assert case.status_code == run.status_code == 200
    with SessionLocal() as db:
        user = User(username=f"executor-{uuid4().hex[:12]}", full_name="Executor", password_hash="unused",
                    is_active=membership != "inactive", deleted=1 if membership == "deleted" else 0)
        db.add(user)
        db.flush()
        tester_id = user.id
        if membership in {"member", "inactive", "deleted", "other_project"}:
            member_project_id = project_id
            if membership == "other_project":
                other = client.post("/api/v1/projects", json={"name": f"Other-{uuid4().hex[:8]}"})
                assert other.status_code == 200, other.text
                member_project_id = other.json()["id"]
            role_id = db.query(Role.id).filter(Role.enabled.is_(True)).first()[0]
            db.add(ProjectMember(project_id=member_project_id, user_id=tester_id, role_id=role_id))
        db.commit()
    response = client.post(f"/api/v1/test-runs/{run.json()['id']}/cases", json={
        "test_case_ids": [case.json()["id"]], "tester_id": None if membership == "unassigned" else tester_id,
    })
    if membership in {"member", "unassigned"}:
        assert response.status_code == 200, response.text
        expected_tester = None if membership == "unassigned" else tester_id
        assert response.json()[0]["tester_id"] == expected_tester
    else:
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "TEST_RUN_TESTER_NOT_PROJECT_MEMBER"
        records = client.get("/api/v1/test-run-cases").json()
        assert not any(item["test_run_id"] == run.json()["id"] for item in records)
