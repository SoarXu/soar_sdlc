"""GitHub.com and Enterprise Server contracts over local HTTP, without real credentials."""
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.services.jenkins_service import process_jenkins_jobs
from app.services.pull_service import publish_gates
from test_configured_work_item_review_api import _configured_item, _headers
from test_jenkins_integration_api import JOB, connect, remote
from test_repository_integration import BASE, LINKS, NEXT, OUTSIDE, SECRET, SHA


PARENT = "a" * 40
LANDED = "b" * 40
TREE = "c" * 40
PATCH = "diff --git a/order.py b/order.py\n--- a/order.py\n+++ b/order.py\n@@ -1 +1 @@\n-old\n+updated\n"


def commit(sha, message="update", parents=None):
    return {"sha": sha, "parents": [{"sha": p} for p in ([PARENT] if parents is None else parents)],
            "commit": {"message": message, "author": {"name": "Dev", "email": "dev@example.test",
                        "date": "2026-12-10T12:00:00Z"}, "committer": {"name": "CI"}, "tree": {"sha": TREE}}}


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setattr(settings, "git_platform_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())
    state = SimpleNamespace(
        repo={"id": 42, "name": "orders", "full_name": "factory/orders", "default_branch": "main"},
        commits={SHA: commit(SHA)}, hooks=[], statuses=[], calls=[], refs={"main": SHA},
        no_access=set(), diff_error=False, merge_posts=0, token_count=0, missing_mergeability=0,
        pr=dict(number=7, id=999, title="Orders", state="open", merged=False, mergeable=True,
                mergeable_state="clean", merge_commit_sha="f" * 40,
                head=dict(repo=dict(id=42), sha=SHA, ref="feature/x"),
                base=dict(repo=dict(id=42), sha=PARENT, ref="main")),
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data, code=200):
            self.send_response(code)
            self.end_headers()
            self.wfile.write((data if isinstance(data, str) else json.dumps(data)).encode())

        def serve(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            path = url.path
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if path == "/login/oauth/access_token" and self.command == "POST":
                state.token_count += 1
                state.exchange = parse_qs(raw.decode())
                return self.reply(dict(access_token="personal", token_type="bearer", scope="repo"))
            if not path.startswith("/api/v3/"):
                return self.reply({}, 404)
            actor = self.headers.get("Authorization") == "Bearer personal"
            if not actor and self.headers.get("Authorization") != "Bearer service-test":
                return self.reply({}, 401)
            path = path.removeprefix("/api/v3")
            data = json.loads(raw) if raw else {}
            state.calls.append((self.command, path, actor, query))
            if path == "/user":
                return self.reply({"login": "developer" if actor else "automation"})
            if path == "/user/repos" and self.command == "GET":
                return self.reply([state.repo] if actor else [])
            if path in ("/user/repos", "/orgs/factory/repos") and self.command == "POST" and actor:
                state.created = data
                return self.reply(state.repo, 201)
            if path == "/repositories/42":
                return self.reply(state.repo)
            if not path.startswith("/repos/factory/orders/"):
                return self.reply({}, 404)
            path = path.removeprefix("/repos/factory/orders")
            if path == "/hooks":
                if not actor:
                    return self.reply({}, 403)
                if self.command == "GET":
                    return self.reply(state.hooks)
                state.hooks.append(dict(data, id=123))
                return self.reply({"id": 123}, 201)
            if path == "/branches":
                if actor in state.no_access:
                    return self.reply({}, 403)
                return self.reply([dict(name=k, commit={"sha": v}, protected=k == "main") for k, v in state.refs.items()])
            if path.startswith("/git/ref/heads/"):
                branch = path.removeprefix("/git/ref/heads/")
                if branch not in state.refs:
                    return self.reply({}, 404)
                return self.reply(dict(ref="refs/heads/" + branch, object=dict(type="commit", sha=state.refs[branch])))
            if path == "/git/refs" and self.command == "POST":
                if not actor or data.get("sha") != SHA:
                    return self.reply({}, 403)
                branch = data["ref"].removeprefix("refs/heads/")
                state.refs[branch] = data["sha"]
                if getattr(state, "branch_response_error", False):
                    return self.reply({}, 503)
                return self.reply(dict(ref=data["ref"], object=dict(type="commit", sha=SHA)), 201)
            diff = self.headers.get("Accept") == "application/vnd.github.diff"
            if path == "/commits":
                return self.reply(list(state.commits.values()))
            if path.startswith("/commits/"):
                sha = path.split("/")[2]
                if sha not in state.commits:
                    return self.reply({}, 404)
                if path.endswith("/pulls"):
                    return self.reply([state.pr] if sha == LANDED else [])
                if diff:
                    return self.reply("unavailable", 503) if state.diff_error else self.reply(PATCH)
                return self.reply(state.commits[sha])
            if path == "/git/trees/" + TREE:
                return self.reply(dict(sha=TREE, truncated=False, tree=[dict(path="order.py", type="blob",
                                       sha=SHA, mode="100644")]))
            if path == "/compare/" + PARENT + "..." + SHA:
                return self.reply({"merge_base_commit": {"sha": PARENT}})
            if path == "/pulls":
                if self.command == "POST":
                    if not actor:
                        return self.reply({}, 403)
                    state.new_pr = data
                    return self.reply(dict(state.pr, mergeable=None, mergeable_state="unknown"), 201)
                return self.reply([{k: v for k, v in state.pr.items() if k not in {"merged", "mergeable"}}])
            if path == "/pulls/7/commits":
                return self.reply([state.commits[SHA]])
            if path == "/pulls/7":
                if diff:
                    return self.reply(PATCH)
                if state.missing_mergeability:
                    state.missing_mergeability -= 1
                    return self.reply(dict(state.pr, mergeable=None, mergeable_state="unknown"))
                return self.reply(state.pr)
            if path == "/pulls/7/merge" and self.command == "PUT":
                if not actor or data.get("sha") != SHA:
                    return self.reply({}, 409)
                state.merge_posts += 1
                state.pr.update(state="closed", merged=True, merged_at="2026-12-11T12:00:00Z",
                                merge_commit_sha=LANDED, merged_by={"login": "maintainer"})
                state.commits[LANDED] = commit(LANDED, "Merge pull request #7", [PARENT, SHA])
                return self.reply({"merged": True, "sha": LANDED, "message": "Merged"})
            if path == "/statuses/" + SHA and self.command == "POST" and not actor:
                state.statuses.append(data)
                return self.reply(data, 201)
            if path == "/actions/runs" and self.command == "GET" and not actor:
                return self.reply(dict(workflow_runs=[
                    dict(id=90, name="build", head_sha=SHA, status="completed", conclusion="success", secret="hidden"),
                    dict(id=91, name="other", head_sha=NEXT, status="queued")]))
            return self.reply({}, 404)

        do_GET = do_POST = do_PUT = serve

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.web = f"http://127.0.0.1:{server.server_port}"
    state.api = state.web + "/api/v3"
    state.repo["html_url"] = state.web + "/factory/orders"
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def authorize(client, hub):
    response = client.post(BASE + "/git-platforms", json=dict(
        provider="github", name="GitHub Enterprise", base_url=hub.api, access_token="service-test"))
    assert response.status_code == 201, response.text
    cid = response.json()["id"]
    platform = f"{BASE}/git-platforms/{cid}"
    assert client.post(platform + "/test").json()["authenticated_username"] == "automation"
    config = dict(client_id="sample", client_secret="test-only", redirect_uri="http://127.0.0.1:5173/devops")
    configured = client.put(platform + "/oauth", json=config)
    assert configured.status_code == 204, configured.text
    path = f"{BASE}/git-accounts/{cid}/oauth"
    url = urlsplit(client.post(path + "/start").json()["url"])
    assert url.geturl().startswith(hub.web + "/login/oauth/authorize?")
    params = parse_qs(url.query)
    assert params["scope"] == ["repo"] and params["code_challenge_method"] == ["S256"]
    body = dict(code="github-test-only", state=params["state"][0])
    result = client.post(path + "/callback", json=body)
    assert result.json() == {"username": "developer"}, result.text
    assert hub.exchange["code_verifier"] and hub.exchange["code"] == [body["code"]]
    assert client.post(path + "/callback", json=body).status_code == 400
    assert client.post(f"{BASE}/git-accounts/{cid}/verify").json()["username"] == "developer"
    assert hub.token_count == 1
    return cid


def link(client, hub, task):
    cid = authorize(client, hub)
    result = client.post(LINKS, json=dict(project_id=task["project_id"], connection_id=cid, remote_id=42,
                         webhook_secret=SECRET, install_hook={"base_url": "https://sdlc.test"}))
    assert result.status_code == 201, result.text
    linked = result.json()
    assert linked["installed"] and linked["provider"] == "github" and SECRET not in result.text
    hook, = hub.hooks
    assert hook["name"] == "web" and hook["active"] and set(hook["events"]) == {"push", "pull_request"}
    assert hook["config"]["url"] == "https://sdlc.test" + linked["webhook_path"]
    assert hook["config"]["secret"] == SECRET and hook["config"]["content_type"] == "json"
    return linked["repository_id"]


def event(client, hub, rid, *, kind="push", key=SECRET, delivery="delivery-1", **overrides):
    payload = {"repository": hub.repo, "ref": "refs/heads/feature/x", "after": SHA, "before": PARENT,
               "commits": [{"id": SHA, "message": "ignore this unverified description"}], **overrides}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.digest(key.encode(), raw, "sha256").hex()
    return client.post(f"{BASE}/repositories/{rid}/webhook", content=raw, headers={
        "Content-Type": "application/json", "X-Test-No-Auth": "1", "X-GitHub-Delivery": delivery,
        "X-GitHub-Event": kind, "X-Hub-Signature-256": "sha256=" + signature})


def test_public_github_and_enterprise_oauth_hosts(client, hub):
    for i, base in enumerate(["https://github.com/", "https://api.github.com", hub.web, hub.api]):
        created = client.post(BASE + "/git-platforms", json=dict(name=f"site {i}", provider="github",
                              base_url=base, access_token="dummy")).json()
        assert created["base_url"] == ("https://api.github.com" if i < 2 else hub.api)
        cid = created["id"]
        config = dict(client_id="sample", client_secret="test-only", redirect_uri="http://127.0.0.1:5173/devops")
        assert client.put(f"{BASE}/git-platforms/{cid}/oauth", json=config).status_code == 204
        url = client.post(f"{BASE}/git-accounts/{cid}/oauth/start").json()["url"]
        assert url.startswith(("https://github.com" if i < 2 else hub.web) + "/login/oauth/authorize?")
    for invalid in ["http://github.com", "https://github.com/owner/repo", "https://example.test/api/v3/user"]:
        assert client.post(BASE + "/git-platforms", json=dict(name="bad", provider="github",
                           base_url=invalid, access_token="dummy")).status_code == 422


def test_discover_create_and_branch_as_personal_user(client, hub):
    cid = authorize(client, hub)
    endpoint = f"{BASE}/git-platforms/{cid}/repositories"
    assert client.get(endpoint, headers=OUTSIDE).status_code == 403
    repo, = client.get(endpoint).json()
    assert repo["repository_url"] == hub.repo["html_url"] and repo["full_name"] == "factory/orders"
    task = _configured_item("task")
    new = dict(connection_id=cid, project_id=task["project_id"], name="orders", organization="factory")
    assert client.post(LINKS + "/create", json=dict(new, organization="a/b")).status_code == 422
    created = client.post(LINKS + "/create", json=new)
    assert created.status_code == 201, created.text
    assert hub.created["private"] and hub.created["auto_init"]
    rid = created.json()["repository_id"]
    path = f"{LINKS}/{rid}/branches"
    assert client.get(path).json()[0]["sha"] == SHA
    data = dict(name="feature/x", source="main")
    assert client.post(path, json=data, headers=OUTSIDE).status_code == 403
    assert client.post(path, json=data).json() == {"name": data["name"], "sha": SHA}
    assert client.post(path, json=data).status_code == 409
    assert len([r for r in hub.calls if r[0] == "POST" and r[1].endswith("/git/refs")]) == 1
    hub.branch_response_error = True
    assert client.post(path, json=dict(name="feature/y", source="feature/x")).json()["sha"] == SHA
    assert len([r for r in hub.calls if r[0] == "POST" and r[1].endswith("/git/refs")]) == 2


def test_require_personal_and_service_read_access(client, hub):
    cid = authorize(client, hub)
    data = dict(connection_id=cid, project_id=_configured_item("task")["project_id"], remote_id=42)
    hub.no_access = {True}
    assert client.post(LINKS, json=data).status_code == 403
    hub.no_access = {False}
    assert client.post(LINKS, json=data).status_code == 409
    assert client.get(LINKS).json() == []
    hub.no_access.clear()
    hub.repo["archived"] = True
    assert client.post(LINKS, json=data).status_code == 409
    assert client.get(BASE + "/repositories").json() == []


def test_signed_push_project_bound_diff_and_review(client, hub):
    task, other = _configured_item("task"), _configured_item("task")
    rid = link(client, hub, task)
    hub.commits[SHA] = commit(SHA, f"TASK-{task['id']} TASK-{other['id']}")
    assert event(client, hub, rid, key="bad").status_code == 403
    for fields in ({"id": 99}, {"full_name": "other/orders"}, {"html_url": "https://wrong.test/factory/orders"}):
        assert event(client, hub, rid, repository=dict(hub.repo, **fields)).status_code == 403
    assert event(client, hub, rid, kind="ping").json()["accepted"] == 0
    assert event(client, hub, rid, ref="refs/tags/v1").json()["accepted"] == 0
    assert event(client, hub, rid, after="0" * 40).json()["accepted"] == 0
    assert event(client, hub, rid, commits=[{"id": SHA}] * 101).status_code == 422
    assert client.get(BASE + "/commits").json() == []
    assert event(client, hub, rid).status_code == 200
    assert event(client, hub, rid).json()["duplicate"]
    row, = client.get(BASE + "/commits").json()
    assert row["provider"] == "github" and row["parent_shas"] == [PARENT] and row["committer_name"] == "CI"
    assert row["web_url"] == hub.repo["html_url"] + "/commit/" + SHA
    assert row["links"] == [{"object_type": "task", "object_id": task["id"], "review_status": "unsubmitted"}]
    assert row["review_status"] == "unsubmitted"
    assert client.get(BASE + "/commits", headers=OUTSIDE).json() == []
    route = f"{BASE}/work-item-reviews/task/{task['id']}"
    assert client.post(route + "/submit", json={"commit_ids": [row["id"]]},
                       headers=_headers(task["developer"])).status_code == 200
    review = client.get(route + "/context", headers=_headers(task["reviewer"])).json()
    assert review["has_diff"] and "+updated" in review["diff_text"]


def test_history_retry_diff_and_actions_read_only(client, hub):
    rid = link(client, hub, _configured_item("task"))
    hub.diff_error = True
    assert client.post(f"{LINKS}/{rid}/sync", json=dict(branch="main")).json() == {"count": 1}
    row, = client.get(BASE + "/commits").json()
    assert not row["has_diff"]
    hub.diff_error = False
    assert client.post(f"{BASE}/commits/{row['id']}/fetch-diff").json()["has_diff"]
    assert client.get(f"{BASE}/commits/{row['id']}").json()["diff_text"] == PATCH
    route = f"{LINKS}/{rid}/github-actions/runs"
    assert client.get(route, params={"head_sha": SHA}, headers=OUTSIDE).status_code == 403
    assert client.get(route, params={"head_sha": NEXT}).status_code == 404
    runs = client.get(route, params={"head_sha": SHA})
    assert runs.status_code == 200, runs.text
    run, = runs.json()
    assert run["head_sha"] == SHA and run["conclusion"] == "success" and run["id"] == 90
    assert run["url"] == hub.repo["html_url"] + "/actions/runs/90" and "secret" not in run
    assert hub.calls[-1][3]["head_sha"] == [SHA]


def test_github_delivery_is_atomic_and_can_be_retried(client, hub):
    rid = link(client, hub, _configured_item("task"))
    body = dict(after=NEXT, commits=[{"id": SHA}, {"id": NEXT}])
    assert event(client, hub, rid, **body).status_code == 200
    assert not client.get(BASE + "/commits").json()
    events = f"{LINKS}/{rid}/events"
    receipt, = client.get(events).json()
    assert receipt["status"] == "failed"
    hub.commits[NEXT] = commit(NEXT, parents=[SHA])
    assert client.post(f"{events}/{receipt['id']}/retry").status_code == 200
    assert {row["commit_sha"] for row in client.get(BASE + "/commits").json()} == {SHA, NEXT}
    assert client.get(events).json()[0]["accepted"] == 2
    assert event(client, hub, rid, **body).json()["duplicate"]


def test_github_duplicate_hook_preserves_binding_and_existing_hook(client, hub):
    cid = authorize(client, hub)
    task = _configured_item("task")
    response = client.post(LINKS, json=dict(connection_id=cid, project_id=task["project_id"], remote_id=42))
    rid = response.json()["repository_id"]
    hook = {"id": 15, "config": {"url": "https://sdlc.test" + response.json()["webhook_path"]}}
    hub.hooks.append(hook)
    assert client.post(f"{LINKS}/{rid}/install-hook", json={"base_url": "https://sdlc.test"}).status_code == 409
    assert hub.hooks == [hook]
    assert client.get(LINKS).json()[0]["repository_id"] == rid


def test_push_triggers_only_the_bound_jenkins_job(client, hub, remote):
    task = _configured_item("task")
    rid = link(client, hub, task)
    cid = connect(client, remote)
    result = client.post(BASE + "/jenkins-jobs", json=dict(job_name=JOB, project_id=task["project_id"],
                         repository_id=rid, connection_id=cid, trigger_mode="push", branch_pattern="feature/*"))
    assert result.status_code == 201, result.text
    assert event(client, hub, rid).status_code == 200
    assert event(client, hub, rid, delivery="different").status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[0][1]["COMMIT_SHA"] == [SHA]


def test_pr_gate_verifies_head_and_packages_only_actual_merge(client, hub, remote):
    task = _configured_item("task")
    rid = link(client, hub, task)
    hub.commits[SHA] = commit(SHA, f"TASK-{task['id']} implement")
    cid = connect(client, remote)
    remote.extra_jobs["package"] = {"params": ["COMMIT_SHA"], "builds": []}
    jobs = []
    for name in (JOB, "package"):
        result = client.post(BASE + "/jenkins-jobs", json=dict(job_name=name, project_id=task["project_id"],
                             repository_id=rid, connection_id=cid, trigger_mode="manual"))
        assert result.status_code == 201, result.text
        jobs.append(result.json()["id"])
    path = f"{LINKS}/{rid}"
    assert client.put(path + "/pipeline", json=dict(target_branch="main", verify_job_id=jobs[0],
                      package_job_id=jobs[1], publish_status=True)).status_code == 200
    assert client.put(path + "/merge-policy", json=dict(require_work_item=True, require_code_review=True,
                      require_build=True)).status_code == 200
    hub.missing_mergeability = 1
    data = dict(title="Orders", head="feature/x", base="main", body="updates")
    created = client.post(path + "/pulls", json=data)
    assert created.status_code == 201, created.text
    pr = created.json()
    assert hub.new_pr == data and pr["number"] == 7 and pr["url"].endswith("/pull/7")
    assert not pr["merge_sha"] and not pr["gate"]["ready"] and pr["mergeable"]
    route = f"{BASE}/pulls/{pr['id']}"
    payload = dict(head_sha=SHA)
    assert client.get(route + "/diff").json()["diff_text"] == PATCH
    assert client.post(route + "/merge", json=payload).status_code == 409
    assert event(client, hub, rid, kind="pull_request", number=7, action="synchronize").status_code == 200
    hub.pr["mergeable_state"] = "blocked"
    assert client.post(path + "/pulls/sync").json() == {"count": 1}
    assert client.post(route + "/submit", json=payload, headers=_headers(task["developer"])).status_code == 200
    review, = client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    assert client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", headers=_headers(task["reviewer"]),
                       json={"decision": "approve", "remark": "ok"}).status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[-1][1]["COMMIT_SHA"] == [SHA]
    remote.builds = [{"number": 51, "queueId": 91, "result": "SUCCESS",
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    publish_gates()
    assert hub.statuses[-1]["state"] == "success" and hub.statuses[-1]["context"] == "SDLC/main"
    assert client.post(route + "/merge", json=payload).status_code == 409
    hub.pr["mergeable_state"] = "clean"
    publish_gates()
    assert client.get(BASE + "/pulls").json()[0]["gate"]["ready"]
    assert [item["state"] for item in hub.statuses] == ["pending", "success"]
    hub.pr["head"]["sha"] = NEXT
    assert client.get(route + "/diff").status_code == 409
    assert client.post(route + "/merge", json=payload).status_code == 409
    hub.pr["head"]["sha"] = SHA
    hub.pr["head"]["repo"]["id"] = 900
    assert client.post(route + "/merge", json=payload).status_code == 409
    assert client.post(path + "/pulls/sync").json() == {"count": 0}
    hub.pr["head"]["repo"]["id"] = 42
    assert hub.merge_posts == 0
    merged = client.post(route + "/merge", json=payload)
    assert merged.status_code == 200, merged.text
    assert merged.json()["merge_sha"] == LANDED and hub.merge_posts == 1
    assert event(client, hub, rid, kind="pull_request", delivery="merged", action="closed", number=7).status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 2 and remote.posts[-1][1]["COMMIT_SHA"] == [LANDED]
    landed = next(c for c in client.get(BASE + "/commits").json() if c["commit_sha"] == LANDED)
    assert landed["review_status"] == "not_required" and landed["merge_info"]["merged_by"] == "maintainer"
