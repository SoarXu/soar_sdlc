"""GitLab v4 and OAuth at the HTTP boundary, including project-scoped event handling."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.jenkins_service import process_jenkins_jobs
from app.services.pull_service import publish_gates
from test_configured_work_item_review_api import _configured_item, _headers
from test_jenkins_integration_api import JOB, connect, remote
from test_repository_integration import BASE, LINKS, NEXT, OUTSIDE, SECRET, SHA

LANDED = "3" * 40
PARENT = "a" * 40
PATCH = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-before\n+after\n"


def commit(sha, message="update", parents=None):
    return dict(id=sha, message=message, parent_ids=[PARENT] if parents is None else parents,
                author_name="Author", author_email="dev@example.test", committer_name="Committer",
                committed_date="2026-12-19T11:53:40+00:00")


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.setattr(settings, "git_platform_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())
    state = SimpleNamespace(
        repo=dict(id=23, name="Orders", path_with_namespace="team/qa/orders", default_branch="main"),
        commits={SHA: commit(SHA)}, hooks=[], requests=[], statuses=[], branches={}, merged=False, expires=3600,
        mr=dict(iid=8, id=356, state="opened", title="Orders", source_branch="feature/x", target_branch="main",
                source_project_id=23, target_project_id=23, sha=SHA, detailed_merge_status="mergeable",
                diff_refs=dict(head_sha=SHA, base_sha=PARENT, start_sha=PARENT)),
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, status=200):
            self.send_response(status)
            self.end_headers()
            self.wfile.write((body if isinstance(body, str) else json.dumps(body)).encode())

        def handle_api(self):
            path = urlsplit(self.path).path
            params = parse_qs(urlsplit(self.path).query)
            content = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if path == "/gitlab/api/v4/user" and getattr(state, "redirect_profile", False):
                self.send_response(302)
                self.send_header("Location", "/other-service")
                self.end_headers()
                return
            if path == "/other-service":
                state.forwarded = self.headers.get("PRIVATE-TOKEN")
                return self.reply({"username": "wrong-profile"})
            if path == "/gitlab/oauth/token" and self.command == "POST":
                state.exchange = parse_qs(content.decode())
                return self.reply(dict(access_token="personal", expires_in=state.expires, refresh_token="renew"))
            actor = self.headers.get("Authorization") == "Bearer personal"
            if not actor and self.headers.get("PRIVATE-TOKEN") != "service-test":
                return self.reply({}, 401)
            data = json.loads(content) if content else {}
            path = path.removeprefix("/gitlab/api/v4")
            state.requests.append((self.command, path, actor, params))
            if path == "/user":
                return self.reply({"username": "developer" if actor else "automation"})
            if path == "/groups/team%2Fqa":
                return self.reply({"id": 38, "full_path": "team/qa"})
            if path == "/projects":
                if not actor:
                    return self.reply({}, 403)
                if self.command == "POST":
                    state.created = data
                    return self.reply(state.repo, 201)
                return self.reply([state.repo])
            if not path.startswith("/projects/23"):
                return self.reply({}, 404)
            path = path.removeprefix("/projects/23")
            if not path:
                return self.reply(state.repo)
            if path == "/hooks":
                if self.command == "GET":
                    return self.reply(state.hooks)
                if not actor:
                    return self.reply({}, 403)
                state.hooks.append(dict(data, id=99))
                return self.reply({"id": 99}, 201)
            if path == "/repository/branches":
                if not actor and getattr(state, "no_service_code", False):
                    return self.reply({}, 403)
                if actor and getattr(state, "no_personal_code", False):
                    return self.reply({}, 403)
                if self.command == "POST":
                    if not actor or data.get("ref") != "main":
                        return self.reply({}, 403)
                    state.branches[data["branch"]] = dict(name=data["branch"], commit=dict(id=SHA))
                    return self.reply(state.branches[data["branch"]], 201)
                return self.reply(list(state.branches.values()))
            if path == "/repository/compare":
                return self.reply({"commits": list(state.commits.values()),
                                   "compare_timeout": getattr(state, "compare_timeout", False)})
            if path == "/repository/commits":
                return self.reply(list(reversed(list(state.commits.values()))))
            if path.startswith("/repository/commits/"):
                sha = path.split("/")[3]
                if sha not in state.commits:
                    return self.reply({}, 404)
                if path.endswith("/diff"):
                    if getattr(state, "broken_diff", False):
                        return self.reply({}, 503)
                    return self.reply([dict(old_path="a.py", new_path="a.py", diff="@@ -1 +1 @@\n-before\n+after\n")])
                if path.endswith("/merge_requests"):
                    return self.reply([state.mr] if state.merged else [])
                return self.reply(state.commits[sha])
            if path == "/repository/tree":
                return self.reply([dict(path="a.py", mode="100644", type="blob", id=SHA)])
            if path == "/merge_requests":
                if self.command == "POST":
                    if not actor:
                        return self.reply({}, 403)
                    state.created_mr = data
                    return self.reply(getattr(state, "initial_mr", state.mr), 201)
                return self.reply([state.mr])
            if path == "/merge_requests/8":
                return self.reply(state.mr)
            if path == "/merge_requests/8/commits":
                return self.reply([state.commits[SHA]])
            if path == "/merge_requests/8/raw_diffs":
                return self.reply(PATCH)
            if path == "/merge_requests/8/merge" and self.command == "PUT":
                if not actor or data.get("sha") != SHA:
                    return self.reply({}, 409)
                state.merged = True
                state.mr.update(state="merged", merge_commit_sha=LANDED, merge_user={"name": "Maintainer"})
                state.commits[LANDED] = commit(LANDED, "Merge branch", [PARENT, SHA])
                return self.reply(getattr(state, "merge_reply", state.mr))
            if path == "/statuses/" + SHA and self.command == "POST":
                if actor:
                    return self.reply({}, 403)
                state.statuses.append(data)
                return self.reply(data, 201)
            return self.reply({}, 404)

        do_GET = do_POST = do_PUT = handle_api

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}/gitlab"
    state.repo["web_url"] = state.url + "/team/qa/orders"
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def authorize(client, lab, name="GitLab test"):
    result = client.post(BASE + "/git-platforms", json=dict(
        name=name, provider="gitlab", access_token="service-test", base_url=lab.url))
    assert result.status_code == 201, result.text
    cid = result.json()["id"]
    platform = f"{BASE}/git-platforms/{cid}"
    assert client.post(platform + "/test").json()["connection_status"] == "connected"
    config = dict(client_id="test", client_secret="test-only", redirect_uri="http://localhost:5173/devops")
    result = client.put(platform + "/oauth", json=config)
    assert result.status_code == 204, result.text
    path = f"{BASE}/git-accounts/{cid}/oauth"
    start = urlsplit(client.post(path + "/start").json()["url"])
    query = parse_qs(start.query)
    assert start.path == "/gitlab/oauth/authorize" and query["scope"] == ["api"]
    assert query["code_challenge_method"] == ["S256"]
    body = dict(code="sample-code", state=query["state"][0])
    assert client.post(path + "/callback", json=body).json() == {"username": "developer"}
    assert lab.exchange["code_verifier"]
    assert client.post(path + "/callback", json=body).status_code == 400
    return cid


def link(client, lab, task):
    cid = authorize(client, lab)
    response = client.post(LINKS, json=dict(project_id=task["project_id"], connection_id=cid,
                           remote_id=23, webhook_secret=SECRET, install_hook={"base_url": "https://sdlc.test"}))
    assert response.status_code == 201, response.text
    repo = response.json()
    assert repo["installed"] and repo["provider"] == "gitlab"
    assert SECRET not in response.text
    hook, = lab.hooks
    assert hook["url"] == "https://sdlc.test" + repo["webhook_path"]
    assert hook["token"] == SECRET and hook["push_events"] and hook["merge_requests_events"]
    return repo["repository_id"]


def event(client, lab, rid, *, kind="push", token=SECRET, uid="sample", **changes):
    body = {"object_kind": kind, "project": lab.repo, "project_id": 23, **changes}
    headers = {"X-Test-No-Auth": "1", "X-Gitlab-Event": "Push Hook" if kind == "push" else "Merge Request Hook",
               "X-Gitlab-Token": token, "X-Gitlab-Webhook-UUID": uid}
    return client.post(f"{BASE}/repositories/{rid}/webhook", json=body, headers=headers)


def test_gitlab_discovery_creation_and_branches(client, lab):
    lab.expires = 30
    cid = authorize(client, lab)
    path = f"{BASE}/git-platforms/{cid}/repositories"
    assert client.get(path, headers=OUTSIDE).status_code == 403
    repo, = client.get(path).json()
    assert lab.exchange["refresh_token"] == ["renew"]
    assert repo["full_name"] == lab.repo["path_with_namespace"] and repo["repository_url"] == lab.repo["web_url"]
    task = _configured_item("task")
    data = dict(project_id=task["project_id"], connection_id=cid, name="orders", organization="team/qa")
    result = client.post(LINKS + "/create", json=data)
    assert result.status_code == 201, result.text
    assert lab.created["namespace_id"] == 38 and lab.created["visibility"] == "private"
    assert lab.created["initialize_with_readme"]
    rid = result.json()["repository_id"]
    branches = f"{LINKS}/{rid}/branches"
    data = dict(name="feature/totals", source="main")
    assert client.post(branches, json=data, headers=OUTSIDE).status_code == 403
    assert client.post(branches, json=data).json() == {"name": "feature/totals", "sha": SHA}
    assert client.get(branches).json()[0]["name"] == data["name"]


def test_gitlab_service_test_rejects_redirected_profiles(client, lab):
    lab.redirect_profile = True
    created = client.post(BASE + "/git-platforms", json=dict(
        name="redirected", provider="gitlab", access_token="service-test", base_url=lab.url)).json()
    result = client.post(f"{BASE}/git-platforms/{created['id']}/test").json()
    assert not hasattr(lab, "forwarded")
    assert result["connection_status"] == "failed" and not result["authenticated_username"]


def test_bound_push_diff_links_and_review_are_scoped_and_explicit(client, lab):
    task = _configured_item("task")
    other = _configured_item("task")
    rid = link(client, lab, task)
    lab.commits[SHA] = commit(SHA, f"TASK-{task['id']} TASK-{other['id']}")
    payload = dict(ref="refs/heads/main", before=PARENT, after=SHA, commits=[{"id": SHA}], total_commits_count=1)
    assert event(client, lab, rid, token="wrong", **payload).status_code == 403
    assert event(client, lab, rid, project={**lab.repo, "id": 99}, **payload).status_code == 403
    assert event(client, lab, rid, project={**lab.repo, "path_with_namespace": "other/orders"}, **payload).status_code == 403
    assert client.get(BASE + "/commits").json() == []
    assert event(client, lab, rid, **payload).status_code == 200
    assert event(client, lab, rid, **payload).json()["duplicate"]
    row, = client.get(BASE + "/commits").json()
    assert row["project_id"] == task["project_id"] and row["provider"] == "gitlab"
    assert row["web_url"] == lab.repo["web_url"] + "/-/commit/" + SHA
    assert row["parent_shas"] == [PARENT] and row["committer_name"] == "Committer"
    assert row["links"] == [dict(object_type="task", object_id=task["id"], review_status="unsubmitted")]
    assert row["review_status"] == "unsubmitted"
    assert client.get(BASE + "/commits", headers=OUTSIDE).json() == []
    with SessionLocal() as db:
        assert db.get(task["model"], task["id"]).current_state_id == task["from_state_id"]
    route = f"{BASE}/work-item-reviews/task/{task['id']}"
    response = client.post(route + "/submit", json={"commit_ids": [row["id"]]}, headers=_headers(task["developer"]))
    assert response.status_code == 200, response.text
    review = client.get(route + "/context", headers=_headers(task["reviewer"])).json()
    assert review["has_diff"] and "+after" in review["diff_text"]
    assert client.post(BASE + "/gitlab/webhook", json={**payload, "project": lab.repo},
                       headers={"X-Test-No-Auth": "1", "X-Gitlab-Token": SECRET}).status_code == 403


def test_gitlab_requires_background_code_access_before_linking(client, lab):
    task = _configured_item("task")
    cid = authorize(client, lab)
    lab.no_service_code = True
    result = client.post(LINKS, json=dict(project_id=task["project_id"], connection_id=cid, remote_id=23))
    assert result.status_code == 409 and "读取仓库" in result.text
    assert not client.get(LINKS).json() and not client.get(BASE + "/repositories").json()
    lab.no_service_code = False
    lab.no_personal_code = True
    result = client.post(LINKS, json=dict(project_id=task["project_id"], connection_id=cid, remote_id=23))
    assert result.status_code == 403
    assert not client.get(LINKS).json()


def test_gitlab_instances_can_share_id_path_sha_and_delivery_key(client, lab):
    first, second = _configured_item("task"), _configured_item("task")
    rid = link(client, lab, first)
    payload = dict(ref="refs/heads/main", before=PARENT, after=SHA, commits=[{"id": SHA}])
    assert event(client, lab, rid, **payload).status_code == 200
    lab.url = lab.url.replace("127.0.0.1", "localhost")
    lab.repo["web_url"] = lab.url + "/team/qa/orders"
    cid = authorize(client, lab, "Second instance")
    result = client.post(LINKS, json=dict(project_id=second["project_id"], connection_id=cid, remote_id=23,
                                         webhook_secret=SECRET))
    assert result.status_code == 201, result.text
    other = result.json()["repository_id"]
    assert other != rid
    assert event(client, lab, rid, **payload).status_code == 403
    assert event(client, lab, other, **payload).status_code == 200
    assert {(c["repository_id"], c["project_id"]) for c in client.get(BASE + "/commits").json()} == {
        (rid, first["project_id"]), (other, second["project_id"])}


def test_gitlab_mr_pending_creation_changed_head_and_fork(client, lab):
    rid = link(client, lab, _configured_item("task"))
    lab.initial_mr = dict(lab.mr, sha=None, diff_refs=None, detailed_merge_status="preparing")
    result = client.post(f"{LINKS}/{rid}/pulls", json=dict(title="Orders", head="feature/x", base="main"))
    assert result.status_code == 201, result.text
    assert len([r for r in lab.requests if r[:2] == ("POST", "/projects/23/merge_requests")]) == 1
    endpoint = f"{BASE}/pulls/{result.json()['id']}"
    lab.mr["diff_refs"]["head_sha"] = NEXT
    assert client.get(endpoint + "/diff").status_code == 409
    lab.mr.update(sha=NEXT, diff_refs={"head_sha": NEXT})
    assert client.get(endpoint + "/diff").status_code == 409
    assert client.post(endpoint + "/merge", json={"head_sha": SHA}).status_code == 409
    lab.mr.update(source_project_id=999, sha=SHA, diff_refs={"head_sha": SHA})
    assert client.post(endpoint + "/merge", json={"head_sha": SHA}).status_code == 409
    assert client.post(f"{LINKS}/{rid}/pulls/sync").json() == {"count": 0}
    assert not lab.merged


def test_gitlab_merge_pending_and_manual_sync_can_package_without_repeating_merge(client, lab, remote):
    task = _configured_item("task")
    rid = link(client, lab, task)
    cid = connect(client, remote)
    job = client.post(BASE + "/jenkins-jobs", json=dict(job_name=JOB, project_id=task["project_id"],
                      repository_id=rid, connection_id=cid, trigger_mode="manual")).json()
    path = f"{LINKS}/{rid}"
    assert client.put(path + "/pipeline", json=dict(target_branch="main", package_job_id=job["id"])).status_code == 200
    lab.mr.update(state="merged", merge_commit_sha=LANDED)
    lab.commits[LANDED] = commit(LANDED, "Merge", [PARENT, SHA])
    assert client.post(path + "/pulls/sync").status_code == 200
    pr, = client.get(BASE + "/pulls").json()
    assert pr["merge_sha"] == LANDED and pr["can_package"] and not pr["package_status"]
    assert not remote.posts
    endpoint = f"{BASE}/pulls/{pr['id']}/package"
    assert client.post(endpoint, json={"head_sha": LANDED}).status_code == 200
    assert client.post(endpoint, json={"head_sha": LANDED}).status_code == 409
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[0][1]["COMMIT_SHA"] == [LANDED]
    assert not any(path.endswith("/merge") for _, path, _, _ in lab.requests)


def test_sync_and_retry_missing_diff(client, lab):
    task = _configured_item("task")
    rid = link(client, lab, task)
    lab.broken_diff = True
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": "main"}).json() == {"count": 1}
    row, = client.get(BASE + "/commits").json()
    assert not row["has_diff"]
    lab.broken_diff = False
    assert client.post(f"{BASE}/commits/{row['id']}/fetch-diff").json() == {"has_diff": True}
    assert client.get(f"{BASE}/commits/{row['id']}").json()["diff_text"] == PATCH


def test_mr_requires_approved_head_then_builds_landed_commit(client, lab, remote):
    task = _configured_item("task")
    rid = link(client, lab, task)
    lab.commits[SHA] = commit(SHA, f"TASK-{task['id']} implement")
    cid = connect(client, remote)
    remote.extra_jobs["package"] = {"params": ["COMMIT_SHA"], "builds": []}
    jobs = []
    for name in (JOB, "package"):
        result = client.post(BASE + "/jenkins-jobs", json=dict(job_name=name, project_id=task["project_id"],
                             repository_id=rid, connection_id=cid, trigger_mode="manual"))
        assert result.status_code == 201, result.text
        jobs.append(result.json()["id"])
    path = f"{LINKS}/{rid}"
    pipeline = dict(target_branch="main", verify_job_id=jobs[0], package_job_id=jobs[1], publish_status=True)
    assert client.put(path + "/pipeline", json=pipeline).status_code == 200
    assert client.put(path + "/merge-policy", json=dict(
        require_work_item=True, require_code_review=True, require_build=True)).status_code == 200
    result = client.post(path + "/pulls", json=dict(title="Orders", head="feature/x", base="main", body="updates"))
    assert result.status_code == 201, result.text
    pr = result.json()
    assert lab.created_mr["source_branch"] == "feature/x" and lab.created_mr["target_branch"] == "main"
    assert pr["number"] == 8 and pr["url"].endswith("/-/merge_requests/8") and not pr["gate"]["ready"]
    endpoint = f"{BASE}/pulls/{pr['id']}"
    assert client.get(endpoint + "/diff").json()["diff_text"] == PATCH
    assert client.post(endpoint + "/merge", json={"head_sha": SHA}).status_code == 409
    assert event(client, lab, rid, kind="merge_request", object_attributes={"iid": 8}).status_code == 200
    lab.mr["detailed_merge_status"] = "ci_must_pass"
    assert client.post(path + "/pulls/sync").status_code == 200
    assert client.post(endpoint + "/submit", json={"head_sha": SHA}, headers=_headers(task["developer"])).status_code == 200
    review, = client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    decision = client.post(f"{BASE}/work-item-reviews/{review['id']}/decision",
                           headers=_headers(task["reviewer"]), json={"decision": "approve", "remark": "ok"})
    assert decision.status_code == 200, decision.text
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[0][1]["COMMIT_SHA"] == [SHA]
    remote.builds = [{"number": 51, "queueId": 91, "result": "SUCCESS",
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    publish_gates()
    assert lab.statuses[-1]["state"] == "success"
    assert client.post(endpoint + "/merge", json={"head_sha": SHA}).status_code == 409
    lab.mr["detailed_merge_status"] = "mergeable"
    lab.merge_reply = dict(lab.mr, detailed_merge_status="checking")
    assert client.post(path + "/pulls/sync").status_code == 200
    assert client.post(endpoint + "/merge", json={"head_sha": NEXT}).status_code == 409
    assert not lab.merged
    merged = client.post(endpoint + "/merge", json={"head_sha": SHA})
    assert merged.status_code == 200, merged.text
    assert merged.json()["merge_sha"] == LANDED
    assert event(client, lab, rid, kind="merge_request", uid="landed", object_attributes={"iid": 8}).status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 2 and remote.posts[-1][1]["COMMIT_SHA"] == [LANDED]
    landed = next(c for c in client.get(BASE + "/commits").json() if c["commit_sha"] == LANDED)
    assert landed["review_status"] == "not_required" and landed["merge_info"]["merged_by"] == "Maintainer"


def test_gitlab_truncated_push_recovers_all_commits_without_guessing(client, lab):
    task = _configured_item("task")
    rid = link(client, lab, task)
    shas = [f"{i:040x}" for i in range(1, 22)]
    lab.commits = {sha: commit(sha, parents=[shas[i - 1] if i else PARENT]) for i, sha in enumerate(shas)}
    body = dict(ref="refs/heads/main", before=PARENT, after=shas[-1], total_commits_count=21,
                commits=[{"id": s} for s in shas[1:]])
    assert event(client, lab, rid, **dict(body, total_commits_count=101)).status_code == 422
    lab.compare_timeout = True
    response = event(client, lab, rid, **body)
    assert response.status_code == 200
    receipt, = client.get(f"{LINKS}/{rid}/events").json()
    assert receipt["status"] == "failed" and not client.get(BASE + "/commits").json()
    lab.compare_timeout = False
    assert client.post(f"{LINKS}/{rid}/events/{receipt['id']}/retry").status_code == 200
    assert {r["commit_sha"] for r in client.get(BASE + "/commits").json()} == set(shas)
    assert client.get(f"{LINKS}/{rid}/events").json()[0]["accepted"] == 21


def test_legacy_gitlab_hook_does_not_auto_register_anonymous_projects(client):
    payload = dict(project={"id": 991}, ref="refs/heads/main", commits=[{"id": SHA}])
    for headers in ({"X-Test-No-Auth": "1"}, OUTSIDE):
        assert client.post(BASE + "/gitlab/webhook", json=payload, headers=headers).status_code == 403
    assert not client.get(BASE + "/repositories").json()
    assert not client.get(BASE + "/commits").json()
