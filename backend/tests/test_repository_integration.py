"""Exercise project-bound Git events through the real SDLC HTTP stack."""
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit, parse_qs

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.task import Task
from test_configured_work_item_review_api import _configured_item, _headers

BASE = "/api/v1/devops"
LINKS = BASE + "/repository-links"
SECRET = "isolated-repo-hmac"
SHA = "1" * 40
NEXT = "2" * 40
OUTSIDE = _headers("bob")


@pytest.fixture()
def git_remote(monkeypatch):
    monkeypatch.setattr(settings, "git_platform_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())
    state = SimpleNamespace(posts=[], gets=[], hooks=[], commits={}, trees={}, pulls=[], branches=[], broken_diff=False,
                            repo={"id": 23, "full_name": "team/orders", "default_branch": "main"},
                            token="fake-local-test-credential")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def result(self, body, status=200):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body.encode() if isinstance(body, str) else json.dumps(body).encode())

        def do_GET(self):
            auth = self.headers.get("Authorization")
            if auth in ("Bearer oauth-test", "Bearer rotated-token") and self.path == "/api/v1/user":
                return self.result({"login": "oauth-user"})
            if auth not in ("token " + state.token, "Bearer rotated-token", "Bearer oauth-test"):
                return self.result({}, 401)
            path = urlsplit(self.path).path.removeprefix("/api/v1")
            state.gets.append(path)
            if path == "/user":
                return self.result({"login": "tester"})
            if path == "/user/repos":
                return self.result([state.repo])
            if path == "/repositories/23":
                return self.result(state.repo)
            path = path.removeprefix("/repos/team/orders")
            if path == "/branches":
                return self.result(state.branches)
            if path == "/hooks":
                return self.result(state.hooks)
            if path == "/commits":
                return self.result(list(state.commits.values()))
            if path.startswith("/git/trees/") and path.split("/")[-1] in state.trees:
                return self.result(state.trees[path.split("/")[-1]])
            if path.startswith("/commits/") and path.endswith("/pull"):
                for pull in state.pulls:
                    if path == f"/commits/{pull.get('merge_commit_sha')}/pull":
                        return self.result(pull)
            if path == "/pulls":
                return self.result(state.pulls)
            if path.startswith("/pulls/"):
                for pull in state.pulls:
                    if path == f"/pulls/{pull['number']}":
                        return self.result(pull)
                    if path == f"/pulls/{pull['number']}/commits":
                        return self.result(getattr(state, "pull_commits", [state.commits[pull["head"]["sha"]]]))
            if path.startswith("/git/commits/"):
                name = path.split("/")[-1]
                if name.endswith(".diff"):
                    if state.broken_diff:
                        return self.result({"message": state.token}, 503)
                    return self.result("diff --git a/test b/test\n+added " + name[:8])
                if name in state.commits:
                    return self.result(state.commits[name])
            return self.result({}, 404)

        def do_POST(self):
            if self.path == "/login/oauth/access_token":
                params = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                state.exchange = params
                token = "rotated-token" if "refresh_token" in params else "oauth-test"
                return self.result({"access_token": token, "refresh_token": "refresh-test", "expires_in": getattr(state, "expires", 3600)})
            if self.headers.get("Authorization") not in ("token " + state.token, "Bearer rotated-token", "Bearer oauth-test"):
                return self.result({}, 401)
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            path = self.path.removeprefix("/api/v1/repos/team/orders")
            state.posts.append((path, data))
            if path in ("/api/v1/user/repos", "/api/v1/orgs/team/repos"):
                if data["name"] == "taken":
                    return self.result({}, 409)
                owner = "tester" if path.endswith("/user/repos") else "team"
                state.repo["full_name"] = f"{owner}/{data['name']}"
                return self.result(state.repo, 201)
            if path == "/hooks":
                if getattr(state, "deny_hook", False):
                    return self.result({"message": state.token}, 403)
                state.hooks.append({"id": 81, "config": {"url": data["config"]["url"]}})
                return self.result({"id": 81, "config": data["config"]}, 201)
            if path == "/branches":
                return self.result({"name": data["new_branch_name"], "commit": {"id": SHA}}, 201)
            if path.startswith("/statuses/"):
                return self.result({"id": 16}, 201)
            if path == "/pulls" and state.pulls:
                return self.result(state.pulls[0], 201)
            return self.result({}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    state.repo["html_url"] = state.url + "/team/orders"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def connect_git(client, remote):
    r = client.post(BASE + "/git-platforms", json={"name": "Local Git", "provider": "gitea",
                    "access_token": remote.token, "base_url": remote.url})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert client.post(f"{BASE}/git-platforms/{cid}/test").json()["connection_status"] == "connected"
    config = {"client_id": "app", "client_secret": "test-secret", "redirect_uri": "http://localhost:5173/devops"}
    assert client.put(f"{BASE}/git-platforms/{cid}/oauth", json=config).status_code == 204
    authorize_git(client, cid)
    return cid


def authorize_git(client, cid, headers=None):
    path = f"{BASE}/git-accounts/{cid}/oauth"
    url = client.post(path + "/start", headers=headers).json()["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert client.post(path + "/callback", headers=headers, json={"code": "test", "state": state}).status_code == 200


def test_git_oauth_authorization_and_refresh(client, git_remote):
    git_remote.expires = 30
    cid = connect_git(client, git_remote)
    admin = f"{BASE}/git-platforms/{cid}/oauth"
    path = f"{BASE}/git-accounts/{cid}/oauth"
    config = {"client_id": "app", "client_secret": "test-secret", "redirect_uri": "http://localhost:5173/devops"}
    assert client.put(admin, headers=OUTSIDE, json=config).status_code == 403
    assert client.put(admin, json=config).status_code == 204
    assert "test-secret" not in client.get(admin).text
    start = client.post(path + "/start").json()
    query = parse_qs(urlsplit(start["url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    body = {"state": query["state"][0], "code": "test-code"}
    assert client.post(path + "/callback", headers=OUTSIDE, json=body).status_code == 400
    result = client.post(path + "/callback", json=body)
    assert result.json() == {"username": "oauth-user"}
    assert git_remote.exchange["code"] == ["test-code"]
    assert client.post(path + "/callback", json=body).status_code == 400
    assert client.get(BASE + "/git-accounts").json()[0]["oauth_bound"]
    assert client.get(f"{BASE}/git-platforms/{cid}/repositories").json()[0]["id"] == 23
    assert git_remote.exchange["refresh_token"] == ["refresh-test"]
    assert client.delete(admin).status_code == 204
    assert not client.get(BASE + "/git-accounts").json()[0]["verified"]


def test_personal_git_accounts_are_isolated(client, git_remote):
    cid = connect_git(client, git_remote)
    path = f"{BASE}/git-accounts/{cid}"
    listing = BASE + "/git-accounts"
    discover = f"{BASE}/git-platforms/{cid}/repositories"
    assert client.get(listing, headers=OUTSIDE).json()[0]["authenticated_username"] is None
    assert client.get(BASE + "/git-platforms", headers=OUTSIDE).status_code == 403
    assert client.get(discover, headers=OUTSIDE).status_code == 403
    assert client.post(path + "/verify", headers=OUTSIDE, json={"access_token": git_remote.token}).status_code == 422
    assert client.put(path, headers=OUTSIDE, json={"access_token": git_remote.token}).status_code == 405
    assert client.get(discover, headers=OUTSIDE).status_code == 403
    authorize_git(client, cid, OUTSIDE)
    assert git_remote.token not in client.get(listing, headers=OUTSIDE).text
    assert client.get(discover, headers=OUTSIDE).status_code == 200
    assert client.post(path + "/verify").status_code == 200
    assert client.delete(path, headers=OUTSIDE).status_code == 204
    assert client.get(discover, headers=OUTSIDE).status_code == 403
    assert client.get(listing).json()[0]["authenticated_username"] == "oauth-user"


def repo_link(client, remote, item, **kwargs):
    cid = connect_git(client, remote)
    data = {"connection_id": cid, "remote_id": 23, "project_id": item["project_id"],
            "webhook_secret": SECRET, **kwargs}
    response = client.post(LINKS, json=data)
    assert response.status_code == 201, response.text
    assert SECRET not in response.text and remote.token not in response.text
    return response.json()["repository_id"]


def git_commit(sha, message):
    return {"sha": sha, "commit": {"message": message, "author": {"name": "Example", "date": "2026-12-15T06:00:00Z"}}}


def signed(client, rid, body, *, delivery="evt-1", event="push", secret=SECRET):
    raw = json.dumps(body).encode()
    headers = {"X-Test-No-Auth": "1", "Content-Type": "application/json", "X-Gitea-Delivery": delivery,
               "X-Gitea-Event": event, "X-Gitea-Signature": hmac.digest(secret.encode(), raw, "sha256").hex()}
    return client.post(f"{BASE}/repositories/{rid}/webhook", content=raw, headers=headers)


def push(sha, message, ref="feature/orders"):
    return {"repository": {"id": 23, "full_name": "team/orders"}, "ref": f"refs/heads/{ref}", "after": sha,
            "commits": [{"id": sha, "message": message, "author": {"name": "Example"}}]}


@pytest.mark.parametrize("org,owner", [("", "tester"), ("team", "team")])
def test_create_remote_repository(client, git_remote, org, owner):
    task = _configured_item("task")
    data = {"connection_id": connect_git(client, git_remote), "project_id": task["project_id"],
            "name": "orders", "organization": org, "description": "Orders"}
    url = LINKS + "/create"
    assert client.post(url, json=data, headers=OUTSIDE).status_code == 403
    assert client.post(url, json={**data, "name": "../orders"}).status_code == 422
    assert not git_remote.posts
    assert client.post(url, json={**data, "name": "taken"}).status_code == 409
    assert not client.get(LINKS).json()
    response = client.post(url, json=data)
    assert response.status_code == 201, response.text
    assert git_remote.posts[-1] == ("/api/v1/orgs/team/repos" if org else "/api/v1/user/repos",
                                    {"name": "orders", "description": "Orders", "auto_init": True, "private": True})
    link = client.get(LINKS).json()[0]
    assert link["full_name"] == f"{owner}/orders"
    assert link["remote_id"] == 23 and link["project_id"] == task["project_id"]


def test_discover_bind_existing_repo_install_hook_explicitly_and_pause(client, git_remote):
    task = _configured_item("task")
    cid = connect_git(client, git_remote)
    path = f"{BASE}/git-platforms/{cid}/repositories"
    assert client.get(path, headers=OUTSIDE).status_code == 403
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()[0]["full_name"] == "team/orders"
    repo = client.post(BASE + "/repositories", json={"name": "team/orders", "provider": "gitea",
                       "external_project_id": "23", "repository_url": git_remote.repo["html_url"]}).json()
    data = {"repository_id": repo["id"], "project_id": task["project_id"], "connection_id": cid,
            "remote_id": 23, "webhook_secret": SECRET}
    assert client.post(LINKS, json=data, headers=OUTSIDE).status_code == 403
    r = client.post(LINKS, json=data)
    assert r.status_code == 201, r.text
    assert git_remote.posts == []
    assert r.json()["repository_id"] == repo["id"]
    assert client.post(LINKS, json=data).status_code == 409
    assert client.get(LINKS, headers=OUTSIDE).json() == []
    assert client.get(BASE + "/repositories", headers=OUTSIDE).json() == []
    links = client.get(LINKS)
    assert SECRET not in links.text and links.json()[0]["project_id"] == task["project_id"]
    with SessionLocal() as db:
        value = db.execute(text("select secret_encrypted from devops_repository_links")).scalar_one()
        assert value and SECRET not in value
    path = f"{LINKS}/{repo['id']}"
    assert client.delete(f"{BASE}/repositories/{repo['id']}").status_code == 409
    assert client.delete(f"{BASE}/git-platforms/{cid}").status_code == 409
    cfg = {"base_url": "https://sdlc.example"}
    installed = client.post(path + "/install-hook", json=cfg)
    assert installed.status_code == 200 and SECRET not in installed.text
    assert git_remote.posts[0][1]["config"]["url"].endswith(f"/repositories/{repo['id']}/webhook")
    assert git_remote.posts[0][1]["config"]["secret"] == SECRET
    client.post(path + "/install-hook", json=cfg)
    assert len(git_remote.posts) == 1
    assert client.patch(path, json={"enabled": False}).status_code == 200
    assert signed(client, repo["id"], push(SHA, "test")).status_code in (403, 409)
    assert not client.get(BASE + "/commits").json()


def test_push_without_jenkins_fetches_diff_scopes_links_and_waits_for_review(client, git_remote):
    task = _configured_item("task")
    unrelated = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    message = f"TASK-{task['id']} TASK-{unrelated['id']} example"
    payload = push(SHA, message)
    assert signed(client, rid, payload, secret="bad-key").status_code == 403
    assert signed(client, rid, {**payload, "repository": {"id": 24}}).status_code == 403
    assert not client.get(BASE + "/commits").json()
    for _ in range(2):
        response = signed(client, rid, payload)
        assert response.status_code == 200, response.text
    commit, = client.get(BASE + "/commits").json()
    assert commit["review_status"] == "unsubmitted"
    assert [link["object_id"] for link in commit["links"]] == [task["id"]]
    assert commit["project_id"] == task["project_id"]
    path = f"{BASE}/commits/{commit['id']}"
    assert "+added" in client.get(path).json()["diff_text"]
    assert client.get(path, headers=OUTSIDE).status_code in (403, 404)
    assert not client.get(BASE + "/commits", headers=OUTSIDE).json()
    assert not client.get(BASE + "/review-tasks", headers=OUTSIDE).json()
    reviewer = _headers(task["reviewer"])
    assert not client.get(BASE + "/work-item-reviews", headers=reviewer).json()
    with SessionLocal() as db:
        assert db.get(Task, task["id"]).current_state_id == task["from_state_id"]
    body = {"commit_ids": [commit["id"]]}
    submit = f"{BASE}/work-item-reviews/task/{task['id']}/submit"
    assert client.post(submit, json=body, headers=OUTSIDE).status_code == 403
    opened = client.post(submit, json=body, headers=_headers(task["developer"]))
    assert opened.status_code == 200, opened.text
    review, = client.get(BASE + "/work-item-reviews", headers=reviewer).json()
    assert review["latest_commit_id"] == commit["id"]
    assert signed(client, rid, push(NEXT, message), delivery="evt-2").status_code == 200
    assert client.get(BASE + "/work-item-reviews", headers=reviewer).json()[0]["latest_commit_id"] == commit["id"]


def test_branch_creation_ignores_base_and_registers_next_push(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    branch = f"feature/TASK-{task['id']}"
    git_remote.commits[SHA] = git_commit(SHA, "base")
    created = {**push(SHA, "base", branch), "before": "0" * 40, "commits": []}
    assert signed(client, rid, created).json()["accepted"] == 0
    assert client.get(BASE + "/commits").json() == []
    update = {**push(NEXT, "new work", branch), "before": SHA}
    assert signed(client, rid, update, delivery="next").status_code == 200
    row, = client.get(BASE + "/commits").json()
    assert row["branch_name"] == branch
    assert [link["object_id"] for link in row["links"]] == [task["id"]]


def test_branch_sync_preserves_original_branch_and_links(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    assert signed(client, rid, push(SHA, "base", "main")).status_code == 200
    git_remote.commits[SHA] = git_commit(SHA, "base")
    branch = f"feature/TASK-{task['id']}"
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": branch}).status_code == 200
    row, = client.get(BASE + "/commits").json()
    assert row["branch_name"] == "main"
    assert row["links"] == []


def test_backfill_cannot_trigger_build_or_review_and_failed_diff_can_retry(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    git_remote.commits[SHA] = git_commit(SHA, f"TASK-{task['id']} history")
    git_remote.broken_diff = True
    sync = f"{LINKS}/{rid}/sync"
    response = client.post(sync, json={"branch": "main"})
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert client.post(sync, json={"branch": "main"}).status_code == 200
    commit, = client.get(BASE + "/commits").json()
    assert commit["review_status"] == "unsubmitted"
    assert not client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    git_remote.broken_diff = False
    assert client.post(f"{BASE}/commits/{commit['id']}/fetch-diff").status_code == 200
    assert "+added" in client.get(f"{BASE}/commits/{commit['id']}").json()["diff_text"]
    assert not git_remote.posts


def test_failed_event_is_durable_revocable_and_replayable_by_project_manager(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    url = f"{LINKS}/{rid}/events"
    payload = push(SHA, f"TASK-{task['id']} retry")
    git_remote.repo["full_name"] = "moved/repo"
    assert signed(client, rid, payload).status_code == 200
    assert client.get(url, headers=OUTSIDE).status_code == 403
    failed = client.get(url)
    assert failed.status_code == 200 and SECRET not in failed.text and 'TASK-' not in failed.text
    row, = failed.json()
    assert row["status"] == "failed" and row["last_error"]
    retry = f"{url}/{row['id']}/retry"
    assert client.post(retry, headers=_headers(task["developer"])).status_code == 403
    git_remote.repo["full_name"] = "team/orders"
    assert client.post(retry).status_code == 200
    assert client.get(url).json()[0]["status"] == "success"
    assert client.post(retry).status_code == 409
    assert signed(client, rid, payload).json()["duplicate"]
    assert len(client.get(BASE + "/commits").json()) == 1


@pytest.mark.parametrize(("kind", "prefix"), [("requirement", "REQ"), ("task", "TASK"), ("bug", "BUG")])
def test_commit_link_options_use_repository_project_and_work_item_type(client, git_remote, kind, prefix):
    item = _configured_item(kind)
    other = _configured_item(kind)
    rid = repo_link(client, git_remote, item)
    assert signed(client, rid, push(SHA, "no work item")).status_code == 200
    commit, = client.get(BASE + "/commits").json()
    path = f"{BASE}/commits/{commit['id']}/link-options"
    assert client.get(BASE + "/capabilities").json().get("commit_link_options") is True
    params = {"object_type": kind, "project_id": other["project_id"]}
    result = client.get(path, params=params)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["total"] == 1
    option, = data["items"]
    assert option == {"id": item["id"], "title": option["title"], "status_name": "处理中"}
    assert option["title"].startswith("Review ")
    for keyword in (str(item["id"]), f"#{item['id']}", f"{prefix.lower()}-{item['id']}", " Review "):
        assert client.get(path, params={**params, "keyword": keyword}).json()["items"] == [option]
    assert client.get(path, params={**params, "keyword": f"#{other['id']}"}).json()["items"] == []
    assert client.get(path, params={"object_type": "bug" if kind == "task" else "task"}).json()["total"] == 0
    assert client.get(path, params=params, headers=_headers(item["developer"])).status_code == 403
    assert client.get(path, params=params, headers=OUTSIDE).status_code == 403
    assert client.get(BASE + "/commits").json()[0]["links"] == []
    assert client.post(f"{BASE}/commits/{commit['id']}/links",
                       json={"object_type": kind, "object_id": option["id"]}).status_code == 200
    assert client.get(BASE + "/commits").json()[0]["links"] == [
        {"object_type": kind, "object_id": item["id"], "review_status": "unsubmitted"}]


def test_commit_link_options_page_search_and_ignore_deleted_tasks(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    assert signed(client, rid, push(SHA, "no work item")).status_code == 200
    commit, = client.get(BASE + "/commits").json()
    path = f"{BASE}/commits/{commit['id']}/link-options"
    with SessionLocal() as db:
        first = db.get(Task, task["id"])
        db.add_all(Task(project_id=first.project_id, iteration_id=first.iteration_id,
                        workflow_definition_id=first.workflow_definition_id, current_state_id=first.current_state_id,
                        title=title, deleted=deleted)
                   for title, deleted in [("测试通过率 100%", 0), ("测试通过率 90", 0), ("已删除", 1)])
        db.commit()
    params = {"object_type": "task", "page_size": 1}
    page = client.get(path, params=params)
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 3
    assert page.json()["items"][0]["title"] == "测试通过率 90"
    second = client.get(path, params={**params, "page": 2, "keyword": "通过率"}).json()
    assert second["total"] == 2 and second["items"][0]["title"] == "测试通过率 100%"
    assert client.get(path, params={**params, "keyword": "%"}).json()["total"] == 1
    assert client.get(path, params={**params, "keyword": "已删除"}).json()["total"] == 0
    for invalid in ({"object_type": "project"}, {"page": 0}, {"page_size": 101}):
        assert client.get(path, params={**params, **invalid}).status_code == 422
    assert client.patch(f"{LINKS}/{rid}", json={"enabled": False}).status_code == 200
    assert client.get(path, params=params).status_code == 409


def test_manual_link_is_scoped_audited_and_does_not_submit_review(client, git_remote):
    task = _configured_item("task")
    other = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    assert signed(client, rid, push(SHA, "no work item")).status_code == 200
    commit, = client.get(BASE + "/commits").json()
    path = f"{BASE}/commits/{commit['id']}/links"
    data = {"object_type": "task", "object_id": task["id"]}
    assert client.post(path, json=data, headers=OUTSIDE).status_code == 403
    assert client.post(path, json={**data, "object_id": other["id"]}).status_code == 409
    assert client.post(path, json=data).status_code == 200
    assert client.post(path, json=data).status_code == 200
    view = client.get(f"{BASE}/delivery/{task['project_id']}").json()
    assert view["audit"][0]["action"] == "commit.link"
    assert view["trace"][0]["links"] == [{**data, "review_status": "unsubmitted"}]
    assert not client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    assert client.delete(f"{path}/task/{task['id']}").status_code == 200
    assert client.get(BASE + "/commits").json()[0]["links"] == []


def test_legacy_manual_build_and_tokens_do_not_cross_into_managed_history(client, git_remote):
    from app.models.devops import DevopsRepository
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    with SessionLocal() as db:
        db.get(DevopsRepository, rid).access_token_encrypted = "private-ciphertext"
        db.commit()
    assert "private-ciphertext" not in client.get(BASE + "/repositories").text
    signed(client, rid, push(SHA, "managed"))
    result = client.post(BASE + "/jenkins-builds", json={"job_name": "legacy", "build_number": "3",
                         "status": "success", "commit_sha": SHA})
    assert result.status_code == 201 and not result.json()["commit_id"]
    assert not client.get(BASE + "/commits").json()[0]["build_status"]


def test_hook_autosetup_generates_encrypted_secret_and_signed_events_work(client, git_remote):
    from app.core.security import decrypt_integration_secret
    task = _configured_item("task")
    cid = connect_git(client, git_remote)
    request = {"connection_id": cid, "project_id": task["project_id"], "remote_id": 23,
               "install_hook": {"base_url": "http://127.0.0.1:5173/"}}
    assert client.post(LINKS, json=request, headers=OUTSIDE).status_code == 403
    assert not git_remote.posts
    response = client.post(LINKS, json=request)
    assert response.status_code == 201, response.text
    link = response.json()
    assert link["installed"] and link["callback_base_url"] == "http://127.0.0.1:5173"
    rid = link["repository_id"]
    (path, posted), = git_remote.posts
    secret = posted["config"]["secret"]
    assert path == "/hooks" and posted["config"]["url"] == link["callback_base_url"] + link["webhook_path"]
    assert len(bytes.fromhex(secret)) == 32
    assert secret not in response.text and secret not in client.get(LINKS).text
    assert secret not in client.get(BASE + f"/delivery/{task['project_id']}").text
    with SessionLocal() as db:
        value = db.execute(text("select secret_encrypted from devops_repository_links")).scalar_one()
        assert secret not in value and decrypt_integration_secret(value) == secret
    assert signed(client, rid, push(SHA, "secret check"), secret=secret).status_code == 200
    assert signed(client, rid, push(NEXT, "wrong"), secret="wrong-key").status_code == 403
    assert client.post(LINKS, json=request).status_code == 409
    assert len(git_remote.posts) == 1


def test_hook_autosetup_opt_out_and_invalid_settings(client, git_remote):
    task = _configured_item("task")
    cid = connect_git(client, git_remote)
    request = {"connection_id": cid, "project_id": task["project_id"], "remote_id": 23}
    assert client.post(LINKS, json={**request, "webhook_secret": "short"}).status_code == 422
    assert client.post(LINKS, json={**request, "install_hook": {"base_url": "file:///data"}}).status_code == 422
    assert client.get(LINKS).json() == []
    response = client.post(LINKS, json=request)
    assert response.status_code == 201, response.text
    assert not git_remote.posts and not response.json()["installed"]
    rid = response.json()["repository_id"]
    assert client.post(f"{LINKS}/{rid}/install-hook", json={"base_url": "https://sdlc.example"}).status_code == 200
    generated = git_remote.posts[0][1]["config"]["secret"]
    assert len(generated) == 64 and generated not in response.text


def test_hook_autosetup_partial_failure_can_retry_without_relink_or_secret_change(client, git_remote):
    task = _configured_item("task")
    cid = connect_git(client, git_remote)
    setup = {"base_url": "https://sdlc.example"}
    git_remote.deny_hook = True
    request = {"connection_id": cid, "project_id": task["project_id"], "remote_id": 23, "install_hook": setup}
    response = client.post(LINKS, json=request)
    assert response.status_code == 201, response.text
    result = response.json()
    assert not result["installed"] and result["installation_error"] and "403" in result["installation_error"]
    secret = git_remote.posts[0][1]["config"]["secret"]
    assert secret not in response.text and git_remote.token not in response.text
    link, = client.get(LINKS).json()
    assert not link["installed"] and link["callback_base_url"] == setup["base_url"]
    git_remote.deny_hook = False
    installed = client.post(f"{LINKS}/{link['repository_id']}/install-hook", json=setup)
    assert installed.status_code == 200 and installed.json()["installed"]
    assert git_remote.posts[-1][1]["config"]["secret"] == secret
    assert secret not in installed.text and len(git_remote.hooks) == 1


def test_hook_autosetup_keeps_custom_secret_and_does_not_replace_a_matching_hook(client, git_remote):
    task = _configured_item("task")
    cid = connect_git(client, git_remote)
    repo = client.post(BASE + "/repositories", json={"name": "team/orders", "provider": "gitea",
                       "external_project_id": "23", "repository_url": git_remote.repo["html_url"]}).json()
    git_remote.hooks = [{"id": 42, "config": {"url": f"https://sdlc.example{BASE}/repositories/{repo['id']}/webhook"}}]
    response = client.post(LINKS, json={"connection_id": cid, "project_id": task["project_id"], "remote_id": 23,
                           "repository_id": repo["id"], "webhook_secret": SECRET,
                           "install_hook": {"base_url": "https://sdlc.example"}})
    assert response.status_code == 201, response.text
    assert response.json()["installation_error"] and not git_remote.posts
    assert SECRET not in response.text and len(git_remote.hooks) == 1
    assert signed(client, repo["id"], push(SHA, "custom secret")).status_code == 200


def test_hook_autosetup_checks_all_pages_and_rejects_unconfirmed_creation():
    from app.services.gitea_client import GiteaClient
    from fastapi import HTTPException
    client = object.__new__(GiteaClient)
    url = "https://sdlc.example/api/v1/devops/repositories/7/webhook"
    pages = {1: [{"config": {"url": f"https://example.org/{i}"}} for i in range(50)],
             2: [{"config": {"url": url}}]}
    posts = []

    def remote_call(path, *, params=None, data=None):
        if data:
            posts.append(path)
            return {"id": "invalid"}
        return pages.get(params.get("page", 1), [])

    client.call = remote_call
    with pytest.raises(HTTPException) as conflict:
        client.install_hook("team/orders", None, url, SECRET)
    assert conflict.value.status_code == 409 and not posts
    pages[1] = []
    with pytest.raises(HTTPException) as malformed:
        client.install_hook("team/orders", None, url, SECRET)
    assert malformed.value.status_code == 502 and len(posts) == 1


def test_hook_autosetup_missing_encryption_key_leaves_no_link_or_remote_hook(client, git_remote, monkeypatch):
    from app.core.security import SecretConfigurationError
    from app.services import repository_service
    task = _configured_item("task")
    cid = connect_git(client, git_remote)

    def missing_key(value):
        raise SecretConfigurationError("unavailable")

    monkeypatch.setattr(repository_service, "encrypt_integration_secret", missing_key)
    r = client.post(LINKS, json={"connection_id": cid, "project_id": task["project_id"], "remote_id": 23,
                    "install_hook": {"base_url": "https://sdlc.example"}})
    assert r.status_code == 503
    assert not git_remote.posts and not client.get(LINKS).json() and not client.get(BASE + "/repositories").json()
