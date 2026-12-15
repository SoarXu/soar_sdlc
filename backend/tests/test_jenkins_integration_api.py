import base64
from contextlib import contextmanager
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.project import Project
from app.services.workflow_state_service import initial_system_workflow_values


BASE = "/api/v1/devops"
CONNECTIONS = f"{BASE}/jenkins-connections"
JOBS = f"{BASE}/jenkins-jobs"
BUILDS = f"{BASE}/jenkins-builds"
TOKEN = "test-only-api-token"
SHA = "a" * 40
JOB = "CI/order service"
JOB_PATH = "/jenkins/job/CI/job/order%20service"
USER = {"Authorization": f"Bearer {create_access_token('bob')}"}


@contextmanager
def jenkins_server():
    """Local HTTP fixture for the Jenkins JSON, build and queue API boundaries."""
    state = SimpleNamespace(builds=[], posts=[], gets=[], redirect=False, disabled=False, extra_jobs={},
                            artifact=b"sample release", next_queue=91,
                            authenticated=True, identity="ci", parameters=["COMMIT_SHA", "BRANCH_NAME"],
                            queue={"id": 91}, fail=False)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, code=200, location=None):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Jenkins", "2.555.2")
            if location:
                self.send_header("Location", location)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def authenticated(self):
            return self.headers.get("Authorization") == "Basic " + base64.b64encode(f"ci:{TOKEN}".encode()).decode()

        def do_GET(self):
            path = urlsplit(self.path).path
            state.gets.append(path)
            if not self.authenticated():
                return self.reply({"error": TOKEN}, 403)
            if state.redirect:
                return self.reply({}, 302, "/must-not-follow")
            if state.fail:
                return self.reply({"message": TOKEN}, 503)
            if path == "/jenkins/whoAmI/api/json":
                return self.reply({"authenticated": state.authenticated, "name": state.identity})
            if path == "/jenkins/api/json":
                return self.reply({"mode": "NORMAL", "jobs": [
                    {"name": "CI", "_class": "com.cloudbees.hudson.plugins.folder.Folder"},
                ]})
            if path == "/jenkins/job/CI/api/json":
                return self.reply({"jobs": [
                    {"name": "order service", "_class": "org.jenkinsci.plugins.workflow.job.WorkflowJob",
                     "buildable": not state.disabled, "url": "https://unrelated.invalid/job/stub/"},
                ]})
            for name, meta in state.extra_jobs.items():
                for build in meta["builds"]:
                    if path == f"/jenkins/job/{name}/{build['number']}/api/json":
                        return self.reply(build)
                if path == "/jenkins/job/" + name + "/api/json":
                    return self.reply({"fullName": name, "buildable": True, "builds": meta["builds"],
                                       "property": [{"parameterDefinitions": [
                                           {"name": key, "type": "StringParameterDefinition"} for key in meta["params"]
                                       ]}]})
            if path.startswith(JOB_PATH + "/") and path.endswith("/artifact/output.zip"):
                self.send_response(200)
                self.end_headers()
                return self.wfile.write(state.artifact)
            if path == JOB_PATH + "/api/json":
                return self.reply({"fullName": JOB, "buildable": not state.disabled, "builds": state.builds,
                                   "property": [{"parameterDefinitions": [
                                       {"name": name, "type": "StringParameterDefinition"} for name in state.parameters
                                   ]}]})
            if path == "/jenkins/queue/item/91/api/json":
                return self.reply(state.queue)
            return self.reply({}, 404)

        def do_POST(self):
            if not self.authenticated():
                return self.reply({}, 403)
            params = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
            state.posts.append((urlsplit(self.path).path, params))
            self.reply({}, 201, None if getattr(state, "skip_location", False) else f"/jenkins/queue/item/{state.next_queue}/")
            state.next_queue += 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}/jenkins"
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


@pytest.fixture()
def remote(monkeypatch):
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())
    with jenkins_server() as server:
        yield server


def connection_data(remote):
    return {"name": "Local CI", "base_url": remote.url + "/", "username": "ci", "api_token": TOKEN}


def connect(client, remote):
    response = client.post(CONNECTIONS, json=connection_data(remote))
    assert response.status_code == 201, response.text
    cid = response.json()["id"]
    result = client.post(f"{CONNECTIONS}/{cid}/test")
    assert result.status_code == 200 and result.json()["connection_status"] == "connected", result.text
    return cid


def scope(client):
    with SessionLocal() as db:
        project = Project(name=f"CI project {uuid4().hex}", **initial_system_workflow_values(db, "project"))
        db.add(project)
        db.commit()
        project_id = project.id
    repo = client.post(f"{BASE}/repositories", json={
        "provider": "gitlab", "name": "orders", "external_project_id": "700",
    }).json()
    return {"project_id": project_id, "repository_id": repo["id"], "branch_pattern": "feature/*"}


def bind(client, remote, **overrides):
    cid = connect(client, remote)
    payload = {**scope(client), "job_name": JOB, "connection_id": cid, **overrides}
    response = client.post(JOBS, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_connection_is_admin_only_encrypted_and_verified_before_job_discovery(client, remote):
    assert client.get(CONNECTIONS, headers={"X-Test-No-Auth": "1"}).status_code == 401
    assert client.post(CONNECTIONS, json=connection_data(remote), headers=USER).status_code == 403
    response = client.post(CONNECTIONS, json=connection_data(remote))
    assert response.status_code == 201, response.text
    url = f"{CONNECTIONS}/{response.json()['id']}"
    assert TOKEN not in response.text and "encrypted" not in response.text
    assert response.json()["connection_status"] == "pending"
    assert client.get(url + "/jobs").status_code == 409
    assert not remote.gets
    with SessionLocal() as db:
        encrypted = db.execute(text("select api_token_encrypted from devops_jenkins_connections")).scalar_one()
        assert encrypted and TOKEN not in encrypted
    verified = client.post(url + "/test").json()
    assert verified["connection_status"] == "connected" and verified["version"] == "2.555.2"
    assert verified["last_verified_at"]
    assert client.get(url + "/jobs", headers=USER).status_code == 403
    assert client.get(CONNECTIONS, headers=USER).json() == {"can_manage": False, "items": []}
    assert [r["job_name"] for r in client.get(url + "/jobs").json()] == [JOB]
    assert client.put(url, json={"name": "Renamed"}).json()["connection_status"] == "connected"
    assert client.put(url, json={"base_url": "https://another.invalid"}).status_code == 422
    updated = client.put(url, json={"api_token": "wrong"})
    assert updated.json()["connection_status"] == "pending"
    failed = client.post(url + "/test")
    assert failed.json()["connection_status"] == "failed"
    assert TOKEN not in failed.text and "wrong" not in failed.text
    assert client.delete(url).status_code == 204
    assert client.get(CONNECTIONS).json()["items"] == []


def test_connection_rejects_untrusted_urls_redirects_and_anonymous_identity(client, remote):
    for url in ["file:///tmp", "https://name:secret@ci.test", remote.url + "?key=x", remote.url + "/../secret"]:
        assert client.post(CONNECTIONS, json={**connection_data(remote), "base_url": url}).status_code == 422
    cid = connect(client, remote)
    url = f"{CONNECTIONS}/{cid}/test"
    remote.redirect = True
    assert client.post(url).json()["connection_status"] == "failed"
    assert "/must-not-follow" not in remote.gets
    remote.redirect = False
    remote.authenticated = False
    assert client.post(url).json()["connection_status"] == "failed"
    remote.authenticated = True
    remote.identity = "someone else"
    assert client.post(url).json()["connection_status"] == "failed"


def test_binding_validates_the_job_and_scope_and_never_modifies_remote_on_delete(client, remote):
    data = {**scope(client), "job_name": JOB}
    assert client.post(JOBS, json=data).status_code == 422
    data["connection_id"] = connect(client, remote)
    assert client.post(JOBS, json={**data, "project_id": 987654321}).status_code == 404
    assert client.post(JOBS, json={**data, "job_name": "../../bad"}).status_code == 422
    assert client.post(JOBS, json={**data, "job_name": "unknown"}).status_code in {404, 422}
    remote.disabled = True
    assert client.post(JOBS, json=data).status_code == 409
    remote.disabled = False
    bound = client.post(JOBS, json=data)
    assert bound.status_code == 201, bound.text
    job = bound.json()
    assert job["jenkins_url"] == remote.url.replace("/jenkins", JOB_PATH) + "/"
    assert job["trigger_mode"] == "manual"
    assert client.post(JOBS, json=data).status_code == 409
    assert client.get(JOBS, headers=USER).json() == []
    connection_url = f"{CONNECTIONS}/{data['connection_id']}"
    assert client.delete(connection_url).status_code == 409
    assert client.put(connection_url, json={"enabled": 0}).status_code == 200
    assert client.post(f"{JOBS}/{job['id']}/build").status_code == 409
    assert client.delete(f"{JOBS}/{job['id']}").status_code == 204
    assert client.delete(connection_url).status_code == 204
    assert remote.posts == []


def test_manual_trigger_queue_sync_and_build_evidence(client, remote):
    remote.parameters = []
    job = bind(client, remote)
    base = f"{JOBS}/{job['id']}"
    assert client.post(base + "/build", headers=USER).status_code == 403
    result = client.post(base + "/build")
    assert result.status_code == 202, result.text
    assert result.json()["queue_id"] == 91
    assert remote.posts == [(JOB_PATH + "/build", {})]
    commit = client.post(f"{BASE}/commits", json={"commit_sha": SHA, "repository_id": job["repository_id"]}).json()
    remote.queue = {"executable": {"number": 56}}
    remote.builds = [{"number": 56, "building": False, "result": "SUCCESS", "queueId": 91,
                      "timestamp": 1797210000000, "duration": 13100,
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA, "branch": [{"name": "origin/feature/x"}]}},
                                  {"totalCount": 12, "failCount": 1, "urlName": "testReport"}],
                      "artifacts": [{"relativePath": "release/app v1.zip"}]}]
    for _ in range(2):
        synced = client.post(base + "/sync")
        assert synced.status_code == 200, synced.text
    build, = client.get(BUILDS, params={"job_id": job["id"]}).json()
    assert build["build_number"] == "56" and build["status"] == "success"
    assert build["commit_id"] == commit["id"] and build["duration_seconds"] == 13
    assert client.get(f"{BASE}/commits/{commit['id']}").json()["build_status"] == "success"
    assert build["test_total"] == 12 and build["test_failed"] == 1
    assert build["console_url"].endswith("/56/console")
    assert build["artifacts"][0]["url"].endswith("/56/artifact/release/app%20v1.zip")
    assert "raw_payload" not in build
    assert client.get(BUILDS, headers=USER).json() == []
    assert client.post(f"{BASE}/jenkins/webhook", json={"job_name": JOB, "number": 56, "result": "FAILURE"}).status_code == 409
    assert client.get(BUILDS).json()[0]["status"] == "success"
    assert client.get(JOBS).json()[0]["last_run"]["status"] == "success"
    assert build["trigger_user"] == "shuwan.yang"


def test_commit_build_navigation_respects_project_visibility_and_exact_commit(client, remote):
    job = bind(client, remote)
    commit = client.post(f"{BASE}/commits", json={"commit_sha": SHA, "repository_id": job["repository_id"]}).json()
    remote.builds = [
        {"number": 13, "result": "SUCCESS", "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]},
        {"number": 14, "result": "FAILURE", "actions": [{"lastBuiltRevision": {"SHA1": "b" * 40}}]},
    ]
    assert client.post(f"{JOBS}/{job['id']}/sync").status_code == 200
    detail = f"{BASE}/commits/{commit['id']}"
    assert client.get(detail, headers=USER).json()["build_status"] is None
    assert client.get(f"{BASE}/commits", headers=USER).json()[0]["build_status"] is None
    assert client.get(detail).json()["build_status"] == "success"
    params = {"commit_id": commit["id"]}
    assert client.get(BUILDS, params=params, headers=USER).json() == []
    assert [r["build_number"] for r in client.get(BUILDS, params=params).json()] == ["13"]


def test_unregistered_legacy_callback_cannot_write_commit_build_status(client):
    commit = client.post(f"{BASE}/commits", json={"commit_sha": SHA}).json()
    response = client.post(f"{BASE}/jenkins/webhook", headers={"X-Test-No-Auth": "1"},
                           json={"job_name": "unknown", "number": 51, "result": "SUCCESS", "commit_sha": SHA})
    assert response.status_code == 404
    assert client.get(f"{BASE}/commits/{commit['id']}").json()["build_status"] is None


def test_push_dispatch_uses_verified_matching_branch_and_is_idempotent(client, remote):
    job = bind(client, remote, trigger_mode="push", webhook_token="isolated-secret")
    from app.services.jenkins_service import process_jenkins_jobs
    hook = f"{BASE}/gitlab/webhook"
    payload = {"project": {"id": 700}, "ref": "refs/heads/feature/order-form",
               "commits": [{"id": SHA, "message": "order form"}]}
    assert client.post(hook, json=payload).status_code == 403
    assert client.post(hook, json=payload, headers={"X-Gitlab-Token": "wrong"}).status_code == 403
    assert client.get(f"{BASE}/commits").json() == []
    process_jenkins_jobs()
    assert remote.posts == []
    for ref in ("refs/heads/main", "refs/heads/feature/order-form", "refs/heads/feature/order-form"):
        answer = client.post(hook, json={**payload, "ref": ref}, headers={"X-Gitlab-Token": "isolated-secret"})
        assert answer.status_code == 200, answer.text
        process_jenkins_jobs()
    assert remote.posts == [(JOB_PATH + "/buildWithParameters", {
        "COMMIT_SHA": [SHA], "BRANCH_NAME": ["feature/order-form"],
    })]
    assert "isolated-secret" not in client.get(JOBS).text
    assert client.get(JOBS).json()[0]["id"] == job["id"]
    remote.builds = [{"number": 1, "queueId": 91, "building": True}]
    process_jenkins_jobs()
    assert client.get(JOBS).json()[0]["last_run"]["last_error"] is None
    remote.builds = [{"number": 1, "queueId": 91, "result": "SUCCESS",
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    assert client.get(JOBS).json()[0]["last_run"]["last_error"] is None
    assert client.get(BUILDS).json()[0]["commit_id"] == client.get(f"{BASE}/commits").json()[0]["id"]


def test_gitea_push_verifies_raw_signature_before_storing_or_dispatching(client, remote):
    from app.services.jenkins_service import process_jenkins_jobs

    config = scope(client)
    repo = client.post(f"{BASE}/repositories", json={
        "provider": "gitea", "external_project_id": "73", "name": "demo/orders",
    }).json()
    token = "isolated-test-secret"
    linked = client.post(JOBS, json={
        **config, "repository_id": repo["id"], "job_name": JOB, "connection_id": connect(client, remote),
        "trigger_mode": "push", "webhook_token": token,
    })
    assert linked.status_code == 201, linked.text
    body = json.dumps({"ref": "refs/heads/feature/quote", "repository": {"id": 73},
                       "commits": [{"id": SHA, "message": "test push"}]}).encode()
    signature = hmac.digest(token.encode(), body, "sha256").hex()
    headers = {"X-Test-No-Auth": "1", "Content-Type": "application/json", "X-Gitea-Event": "push",
               "X-Gitea-Signature": signature}
    hook = f"{BASE}/gitea/webhook"
    assert client.post(hook, content=body + b" ", headers=headers).status_code == 403
    assert client.get(f"{BASE}/commits").json() == []
    for _ in range(2):
        assert client.post(hook, content=body, headers=headers).status_code == 200
        process_jenkins_jobs()
    commit, = client.get(f"{BASE}/commits").json()
    assert (commit["provider"], commit["repository_id"]) == ("gitea", repo["id"])
    assert len(remote.posts) == 1
    assert remote.posts[0][1] == {"COMMIT_SHA": [SHA], "BRANCH_NAME": ["feature/quote"]}


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_approval_dispatch_requires_the_bound_project_and_successful_review(client, remote, decision):
    from test_configured_work_item_review_api import _configured_item
    from app.services.jenkins_service import process_jenkins_jobs

    task = _configured_item("task")
    unrelated = _configured_item("task")
    job = bind(client, remote, trigger_mode="approved", project_id=task["project_id"])
    for item, sha in ((unrelated, "b" * 40), (task, SHA)):
        client.post(f"{BASE}/commits", json={"repository_id": job["repository_id"], "commit_sha": sha,
                    "branch_name": "feature/review", "message": f"TASK-{item['id']} changes"})
        headers = {"Authorization": f"Bearer {create_access_token(item['reviewer'])}"}
        review, = client.get(f"{BASE}/work-item-reviews", headers=headers).json()
        result = client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", headers=headers,
                             json={"decision": decision, "remark": "sample reason"})
        assert result.status_code == 200, result.text
        assert not remote.posts
        process_jenkins_jobs()
    assert len(remote.posts) == (1 if decision == "approve" else 0)
    if decision == "approve":
        assert remote.posts[0][1]["COMMIT_SHA"] == [SHA]


def test_signed_gitea_event_can_wait_for_review_without_a_push_build(client, remote):
    from test_configured_work_item_review_api import _configured_item
    from app.services.jenkins_service import process_jenkins_jobs

    task = _configured_item("task")
    repo = client.post(f"{BASE}/repositories", json={
        "provider": "gitea", "external_project_id": "86", "name": "demo/approval",
    }).json()
    token = "isolated-review-secret"
    job = bind(client, remote, project_id=task["project_id"], repository_id=repo["id"],
               trigger_mode="approved", webhook_token=token)
    assert job["has_webhook_token"] and token not in client.get(JOBS).text
    body = json.dumps({"ref": "refs/heads/feature/approval", "repository": {"id": 86},
                       "commits": [{"id": SHA, "message": f"TASK-{task['id']} changes"}]}).encode()
    headers = {"X-Test-No-Auth": "1", "Content-Type": "application/json", "X-Gitea-Event": "push",
               "X-Gitea-Signature": hmac.digest(token.encode(), body, "sha256").hex()}
    assert client.post(f"{BASE}/gitea/webhook", content=body, headers=headers).json() == {"accepted": 1}
    process_jenkins_jobs()
    assert remote.posts == []
    actor = {"Authorization": f"Bearer {create_access_token(task['reviewer'])}"}
    review, = client.get(f"{BASE}/work-item-reviews", headers=actor).json()
    result = client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", headers=actor,
                         json={"decision": "approve"})
    assert result.status_code == 200, result.text
    process_jenkins_jobs()
    assert len(remote.posts) == 1
    assert remote.posts[0][1] == {"COMMIT_SHA": [SHA], "BRANCH_NAME": ["feature/approval"]}
