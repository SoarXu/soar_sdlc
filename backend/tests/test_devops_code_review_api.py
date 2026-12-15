from app.core.security import get_password_hash
from app.db.session import SessionLocal
from app.models.bug import Bug
from app.models.devops import DevopsJenkinsJob
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.user import User
from app.services.iteration_assignment_service import create_unstarted_iteration
from app.services.role_capability_service import role_id_for_capability
from app.services.workflow_state_service import initial_system_workflow_values, initial_workflow_values


def test_commit_and_review_information_requires_login(client):
    for endpoint in ("commits", "commits/1", "review-tasks", "work-item-reviews"):
        response = client.get(f"/api/v1/devops/{endpoint}", headers={"X-Test-No-Auth": "1"})
        assert response.status_code == 401, endpoint


def test_commit_ingest_links_objects_and_creates_review_task(client):
    db = SessionLocal()
    try:
        project = Project(
            name="DevOps 链接验证项目",
            **initial_system_workflow_values(db, "project"),
        )
        db.add(project)
        db.flush()
        iteration = create_unstarted_iteration(db, project.id)
        requirement = Requirement(
            project_id=project.id,
            iteration_id=iteration.id,
            title="REQ DevOps 需求",
            owner_id=None,
            **initial_workflow_values(db, "requirement", project.id),
        )
        db.add(requirement)
        db.flush()
        task = Task(
            project_id=project.id,
            title="TASK DevOps 任务",
            requirement_id=requirement.id,
            **initial_workflow_values(db, "task", project.id),
        )
        db.add(task)
        bug = Bug(
            project_id=project.id,
            title="BUG DevOps 缺陷",
            requirement_id=requirement.id,
            **initial_workflow_values(db, "bug", project.id),
        )
        db.add(bug)
        db.commit()

        response = client.post(
            "/api/v1/devops/commits",
            json={
                "commit_sha": "abc1234567890def",
                "branch_name": "feature/devops-review",
                "message": f"REQ-{requirement.id} TASK-{task.id} BUG-{bug.id} add review hook",
                "diff_text": "diff --git a/app.py b/app.py\n+print('review')",
            },
        )
        assert response.status_code == 201
        commit_id = response.json()["id"]

        req_commits = client.get(f"/api/v1/devops/commits?object_type=requirement&object_id={requirement.id}")
        assert req_commits.status_code == 200
        assert [item["id"] for item in req_commits.json()] == [commit_id]

        detail = client.get(f"/api/v1/devops/commits/{commit_id}")
        assert detail.status_code == 200
        links = {(item["object_type"], item["object_id"]) for item in detail.json()["links"]}
        assert ("requirement", requirement.id) in links
        assert ("task", task.id) in links
        assert ("bug", bug.id) in links
        assert req_commits.json()[0]["links"] == detail.json()["links"]
        assert req_commits.json()[0]["review_status"] == "unsubmitted"
        assert "diff --git" in detail.json()["diff_text"]

        reviews = client.get("/api/v1/devops/review-tasks")
        assert reviews.status_code == 200
        assert any(item["commit_id"] == commit_id and item["status"] == "pending" for item in reviews.json())
    finally:
        db.close()


def test_jenkins_webhook_records_build_and_links_commit(client):
    commit_response = client.post(
        "/api/v1/devops/commits",
        json={
            "commit_sha": "def1234567890abc",
            "message": "prepare jenkins integration",
        },
    )
    assert commit_response.status_code == 201
    commit_id = commit_response.json()["id"]

    # Existing registrations still accept legacy callbacks. New bindings require a verified instance.
    with SessionLocal() as db:
        legacy = DevopsJenkinsJob(job_name="soar-sdlc-backend", jenkins_url="http://jenkins.example/job/soar-sdlc-backend")
        db.add(legacy)
        db.commit()
        job_id = legacy.id

    build_response = client.post(
        "/api/v1/devops/jenkins/webhook",
        json={
            "job_name": "soar-sdlc-backend",
            "build_number": "42",
            "build_url": "http://jenkins.example/job/soar-sdlc-backend/42",
            "branch_name": "main",
            "commit_sha": "def1234567890abc",
            "status": "success",
            "duration_seconds": 35,
        },
    )
    assert build_response.status_code == 200
    build = build_response.json()
    assert build["job_id"] == job_id
    assert build["commit_id"] == commit_id
    assert build["status"] == "success"

    list_response = client.get(f"/api/v1/devops/jenkins-builds?job_id={job_id}")
    assert list_response.status_code == 200
    assert [item["build_number"] for item in list_response.json()] == ["42"]
    assert client.get(f"/api/v1/devops/commits/{commit_id}").json()["build_status"] == "success"
    commits = client.get("/api/v1/devops/commits").json()
    summary = next(row for row in commits if row["id"] == commit_id)
    assert summary["build_status"] == "success"
    assert summary["review_status"] == "unlinked"
    assert "diff_text" not in summary and "raw_payload" not in summary
    client.post("/api/v1/devops/jenkins/webhook", json={
        "job_name": "soar-sdlc-backend", "build_number": "43",
        "commit_sha": "def1234567890abc", "status": "FAILURE",
    })
    assert client.get(f"/api/v1/devops/commits/{commit_id}").json()["build_status"] == "failure"


def test_commit_review_task_assigns_development_lead(client):
    db = SessionLocal()
    try:
        role_id = role_id_for_capability(db, "development_lead")
        project = Project(name="Review assignment", **initial_system_workflow_values(db, "project"))
        db.add(project)
        user = User(
            username="review_lead",
            full_name="Review Lead",
            password_hash=get_password_hash("User123456"),
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(ProjectMember(project_id=project.id, user_id=user.id, role_id=role_id))
        item = Task(project_id=project.id, title="Review assignment", **initial_workflow_values(db, "task", project.id))
        db.add(item)
        db.commit()

        response = client.post(
            "/api/v1/devops/commits",
            json={"commit_sha": "lead1234567890abc", "message": f"TASK-{item.id} review"},
        )

        assert response.status_code == 201
        reviews = client.get("/api/v1/devops/review-tasks")
        task = next(item for item in reviews.json() if item["commit_id"] == response.json()["id"])
        assert task["owner_id"] == user.id
    finally:
        db.close()


def test_development_lead_commit_is_assigned_to_another_reviewer(client):
    db = SessionLocal()
    try:
        role_id = role_id_for_capability(db, "development_lead")
        author = User(
            username="lead_author",
            full_name="Lead Author",
            email="lead.author@example.com",
            password_hash=get_password_hash("User123456"),
            is_active=True,
        )
        reviewer = User(
            username="lead_reviewer",
            full_name="Lead Reviewer",
            email="lead.reviewer@example.com",
            password_hash=get_password_hash("User123456"),
            is_active=True,
        )
        db.add_all([author, reviewer])
        db.flush()
        project = Project(
            name="Lead Self Review Project",
            **initial_system_workflow_values(db, "project"),
        )
        db.add(project)
        db.flush()
        task = Task(
            project_id=project.id,
            title="Lead authored task",
            owner_id=author.id,
            **initial_workflow_values(db, "task", project.id),
        )
        db.add(task)
        db.flush()
        db.add(ProjectMember(project_id=project.id, user_id=author.id, role_id=role_id))
        db.add(ProjectMember(project_id=project.id, user_id=reviewer.id, role_id=role_id, is_default_assignee=True))
        db.commit()

        response = client.post(
            "/api/v1/devops/commits",
            json={
                "commit_sha": "selfreview1234567890abc",
                "message": f"TASK-{task.id} development lead change",
                "author_name": "Lead Author",
                "author_email": "lead.author@example.com",
            },
        )

        assert response.status_code == 201
        reviews = client.get("/api/v1/devops/review-tasks")
        task = next(item for item in reviews.json() if item["commit_id"] == response.json()["id"])
        assert task["owner_id"] == reviewer.id
        assert task["owner_id"] != author.id
    finally:
        db.close()
