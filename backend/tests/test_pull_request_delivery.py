"""Gitea PR snapshots, workflow decisions and exact Jenkins results."""
from app.db.session import SessionLocal
from app.services.jenkins_service import process_jenkins_jobs
from test_configured_work_item_review_api import _configured_item, _headers
from test_jenkins_integration_api import connect, remote, JOB
from test_repository_integration import (
    BASE, LINKS, SHA, NEXT, OUTSIDE, git_remote, git_commit, repo_link, signed, push,
)


def pull(remote_git, task, sha=SHA, *, merged=False):
    remote_git.commits[sha] = git_commit(sha, f"TASK-{task['id']} feature")
    result = {"number": 5, "title": f"TASK-{task['id']} order totals", "body": "calculate",
              "state": "closed" if merged else "open", "merged": merged,
              "head": {"sha": sha, "ref": "feature/totals", "repo": {"id": 23}},
              "base": {"ref": "main", "repo": {"id": 23}}, "mergeable": True}
    if merged:
        result["merge_commit_sha"] = "3" * 40
    remote_git.pulls = [result]
    return {"repository": remote_git.repo, "action": "closed" if merged else "opened", "pull_request": result}


def pipeline(client, git_remote, remote, task):
    rid = repo_link(client, git_remote, task)
    cid = connect(client, remote)
    response = client.post(BASE + "/jenkins-jobs", json={"job_name": JOB, "project_id": task["project_id"],
                           "repository_id": rid, "connection_id": cid, "trigger_mode": "manual"})
    assert response.status_code == 201, response.text
    job = response.json()
    data = {"target_branch": "main", "verify_job_id": job["id"], "publish_status": True}
    response = client.put(f"{LINKS}/{rid}/pipeline", json=data)
    assert response.status_code == 200, response.text
    assert client.put(f"{LINKS}/{rid}/merge-policy", json={
        "require_work_item": True, "require_code_review": True, "require_build": True}).status_code == 200
    return rid, job


def test_commit_policy_and_live_links(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    url = f"{LINKS}/{rid}/merge-policy"
    event = pull(git_remote, task, NEXT)
    git_remote.pull_commits = [git_commit(SHA, "unlinked"), git_remote.commits[NEXT]]
    assert signed(client, rid, event, event="pull_request").status_code == 200
    def current():
        return client.get(BASE + "/pulls").json()[0]["gate"]
    gate = current()
    assert gate["ready"] and gate["linked"] == 1 and gate["total"] == 2
    assert gate["commits"][0]["links"] == []
    policy = dict(require_work_item=True, require_code_review=False, require_build=False)
    assert client.put(url, headers=OUTSIDE, json=policy).status_code == 403
    assert client.put(url, json={**policy, "require_build": True}).status_code == 409
    assert client.put(url, json={**policy, "require_work_item": False, "require_code_review": True}).status_code == 422
    assert client.put(url, json=policy).status_code == 200
    assert not current()["ready"]
    cid = gate["commits"][0]["id"]
    ref = {"object_type": "task", "object_id": task["id"]}
    assert client.post(f"{BASE}/commits/{cid}/links", json=ref).status_code == 200
    assert current()["ready"]
    assert client.put(url, json={**policy, "require_code_review": True}).status_code == 200
    assert not current()["ready"]
    git_remote.pulls[0]["mergeable"] = False
    assert client.post(f"{LINKS}/{rid}/pulls/sync").status_code == 200
    assert client.put(url, json={**policy, "require_work_item": False}).status_code == 200
    assert not current()["ready"]


def test_create_branch_and_pr_only_in_managed_repo_and_explicit_sync(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    base = f"{LINKS}/{rid}"
    git_remote.branches = [{"name": "main", "commit": {"id": SHA}, "protected": True}]
    assert client.get(base + "/branches", headers=OUTSIDE).status_code == 403
    assert client.get(base + "/branches").json()[0]["protected"]
    body = {"name": "feature/totals", "source": "main"}
    assert client.post(base + "/branches", json=body, headers=OUTSIDE).status_code == 403
    assert client.post(base + "/branches", json={**body, "name": "../bad"}).status_code == 422
    assert not git_remote.posts
    assert client.post(base + "/branches", json=body).status_code == 201
    assert git_remote.posts[-1][1]["new_branch_name"] == "feature/totals"
    pull(git_remote, task)
    response = client.post(base + "/pulls", json={"title": "TASK-1", "head": "feature/totals", "base": "main"})
    assert response.status_code == 201, response.text
    assert response.json()["head_sha"] == SHA
    assert client.post(base + "/pulls/sync").status_code == 200
    assert len(client.get(BASE + "/pulls").json()) == 1
    assert client.get(BASE + "/pulls", headers=OUTSIDE).json() == []
    assert not client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    assert not any(p[0].startswith("/statuses") or "/merge" in p[0] for p in git_remote.posts)


def test_pr_gate_rejects_stale_build_and_requires_review_of_current_head(client, git_remote, remote):
    task = _configured_item("task")
    rid, job = pipeline(client, git_remote, remote, task)
    event = pull(git_remote, task)
    for _ in range(2):
        response = signed(client, rid, event, event="pull_request")
        assert response.status_code == 200, response.text
    pr, = client.get(BASE + "/pulls").json()
    assert pr["head_sha"] == SHA and pr["links"][0]["object_id"] == task["id"]
    assert not pr["gate"]["ready"]
    path = f"{BASE}/pulls/{pr['id']}"
    assert client.post(path + "/submit", json={"head_sha": NEXT}, headers=_headers(task["developer"])).status_code == 409
    result = client.post(path + "/submit", json={"head_sha": SHA}, headers=_headers(task["developer"]))
    assert result.status_code == 200, result.text
    review, = client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    assert client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", json={"decision": "approve"},
                       headers=_headers(task["reviewer"])).status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[0][1]["COMMIT_SHA"] == [SHA]
    assert not client.get(BASE + "/pulls").json()[0]["gate"]["ready"]
    remote.builds = [{"number": 15, "result": "SUCCESS", "queueId": 91,
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    assert client.get(BASE + "/pulls").json()[0]["gate"]["ready"]
    assert git_remote.posts[-1][0] == "/statuses/" + SHA and git_remote.posts[-1][1]["state"] == "success"
    assert signed(client, rid, pull(git_remote, task, NEXT), event="pull_request", delivery="sync").status_code == 200
    current, = client.get(BASE + "/pulls").json()
    assert current["head_sha"] == NEXT
    assert not current["gate"]["ready"] and not current["gate"]["review_passed"]
    assert client.post(path + "/submit", json={"head_sha": SHA}).status_code == 409
    assert not any("/merge" in entry[0] for entry in git_remote.posts)


def test_managed_repository_can_trigger_jenkins_without_a_second_key(client, git_remote, remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    cid = connect(client, remote)
    body = {"job_name": JOB, "project_id": task["project_id"], "repository_id": rid,
            "connection_id": cid, "trigger_mode": "push"}
    assert client.post(BASE + "/jenkins-jobs", json={**body, "project_id": _configured_item("task")["project_id"]}).status_code == 409
    assert client.post(BASE + "/jenkins-jobs", json=body).status_code == 201
    assert signed(client, rid, push(SHA, "source")).status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 1 and remote.posts[0][1]["COMMIT_SHA"] == [SHA]


def test_merge_build_uses_actual_merge_commit_and_no_delivery_on_branch_mismatch(client, git_remote, remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    cid = connect(client, remote)
    job = client.post(BASE + "/jenkins-jobs", json={"job_name": JOB, "project_id": task["project_id"],
                      "repository_id": rid, "connection_id": cid}).json()
    config = {"target_branch": "main", "package_job_id": job["id"]}
    assert client.put(f"{LINKS}/{rid}/pipeline", json=config).status_code == 200
    event = pull(git_remote, task, merged=True)
    merge_sha = event["pull_request"]["merge_commit_sha"]
    git_remote.commits[merge_sha] = git_commit(merge_sha, "merge")
    assert signed(client, rid, event, event="pull_request").status_code == 200
    process_jenkins_jobs()
    assert len(remote.posts) == 1
    assert remote.posts[0][1] == {"COMMIT_SHA": [merge_sha], "BRANCH_NAME": ["main"]}
    assert not git_remote.posts


def test_only_reviewing_tip_does_not_approve_all_commits_and_wrong_sha_fails_ci(client, git_remote, remote):
    task = _configured_item("task")
    rid, job = pipeline(client, git_remote, remote, task)
    event = pull(git_remote, task, NEXT)
    git_remote.pull_commits = [git_commit(SHA, "first"), git_remote.commits[NEXT]]
    assert signed(client, rid, event, event="pull_request").status_code == 200
    pr, = client.get(BASE + "/pulls").json()
    assert len(pr["commit_ids"]) == 2
    select = {"commit_ids": [pr["commit_ids"][-1]]}
    url = f"{BASE}/work-item-reviews/task/{task['id']}/submit"
    response = client.post(url, json=select, headers=_headers(task["developer"]))
    assert response.status_code == 200, response.text
    review_id = response.json()["id"]
    assert client.post(f"{BASE}/work-item-reviews/{review_id}/decision", json={"decision": "approve"},
                       headers=_headers(task["reviewer"])).status_code == 200
    process_jenkins_jobs()
    remote.builds = [{"number": 15, "result": "SUCCESS", "queueId": 91, "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    gate = client.get(BASE + "/pulls").json()[0]["gate"]
    assert not gate["review_passed"] and not gate["build_passed"] and not gate["ready"]
    assert git_remote.posts[-1][1]["state"] == "failure"
    assert client.delete(f"{BASE}/jenkins-jobs/{job['id']}").status_code == 409


def test_verification_recovers_late_queue_result_without_duplicate_build(client, git_remote, remote):
    task = _configured_item("task")
    rid, job = pipeline(client, git_remote, remote, task)
    remote.next_queue = 119
    assert signed(client, rid, pull(git_remote, task), event="pull_request").status_code == 200
    process_jenkins_jobs()
    assert client.get(BASE + "/pulls").json()[0]["gate"]["build_status"] == "unknown"
    remote.builds = [{"number": 49, "result": "SUCCESS", "queueId": 119, "actions": [{"lastBuiltRevision": {"SHA1": SHA}}]}]
    process_jenkins_jobs()
    assert len(remote.posts) == 1
    gate = client.get(BASE + "/pulls").json()[0]["gate"]
    assert gate["build_passed"] and not gate["ready"] and not gate["run_error"]


def test_retarget_preserves_commit_reviews_but_requires_matching_build(client, git_remote, remote):
    task = _configured_item("task")
    rid, job = pipeline(client, git_remote, remote, task)
    event = pull(git_remote, task)
    assert signed(client, rid, event, event="pull_request").status_code == 200
    pr, = client.get(BASE + "/pulls").json()
    assert client.post(f"{BASE}/pulls/{pr['id']}/submit", json={"head_sha": SHA},
                       headers=_headers(task["developer"])).status_code == 200
    review, = client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    assert client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", json={"decision": "approve"},
                       headers=_headers(task["reviewer"])).status_code == 200
    assert client.get(BASE + "/pulls").json()[0]["gate"]["review_passed"]
    git_remote.pulls[0]["base"]["ref"] = "release"
    assert client.post(f"{LINKS}/{rid}/pulls/sync").status_code == 200
    gate = client.get(BASE + "/pulls").json()[0]["gate"]
    assert gate["review_passed"] and not gate["configured"] and not gate["ready"]


def test_merged_pull_can_retry_failed_package_and_trace_landed_artifact(client, git_remote, remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    cid = connect(client, remote)
    job = client.post(BASE + "/jenkins-jobs", json={"job_name": JOB, "project_id": task["project_id"],
                      "repository_id": rid, "connection_id": cid}).json()
    assert client.put(f"{LINKS}/{rid}/pipeline", json={"target_branch": "main",
                      "package_job_id": job["id"]}).status_code == 200
    event = pull(git_remote, task, merged=True)
    merge = event["pull_request"]["merge_commit_sha"]
    git_remote.commits[merge] = git_commit(merge, "release")
    assert signed(client, rid, event, event="pull_request").status_code == 200
    pr, = client.get(BASE + "/pulls").json()
    retry = f"{BASE}/pulls/{pr['id']}/package"
    assert client.post(retry, json={"head_sha": merge}).status_code == 409
    remote.builds = [{"number": 15, "result": "FAILURE", "queueId": 91,
                      "actions": [{"lastBuiltRevision": {"SHA1": merge}}]}]
    process_jenkins_jobs()
    assert client.get(BASE + "/pulls").json()[0]["package_status"] == "failure"
    assert client.post(retry, json={"head_sha": merge}, headers=_headers(task["developer"])).status_code == 403
    assert client.post(retry, json={"head_sha": SHA}).status_code == 409
    result = client.post(retry, json={"head_sha": merge})
    assert result.status_code == 200, result.text
    remote.builds = [{"number": 16, "result": "SUCCESS", "queueId": 92,
                      "actions": [{"lastBuiltRevision": {"SHA1": merge}}], "artifacts": [{"relativePath": "output.zip"}]}]
    process_jenkins_jobs()
    assert remote.posts[-1][1]["COMMIT_SHA"] == [merge]
    path = BASE + f"/delivery/{task['project_id']}"
    build, = client.get(path).json()["artifacts"]
    release = client.post(BASE + "/releases", json={"project_id": task["project_id"], "build_id": build["build_id"],
                          "version": "vPR", "artifact": "output.zip"})
    assert release.status_code == 201, release.text
    trace = client.get(path, params={"pull_number": 5}).json()["trace"]
    assert len(trace) == 2 and all(x["releases"] == [release.json()["id"]] for x in trace)
    assert client.post(retry, json={"head_sha": merge}).status_code == 409


def test_gitea_reverse_commit_order_and_repo_ids_do_not_drop_earlier_changes(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event = pull(git_remote, task, NEXT)
    for side in ["base", "head"]:
        branch = git_remote.pulls[0][side]
        branch["repo_id"] = branch.pop("repo")["id"]
    git_remote.pull_commits = [git_remote.commits[NEXT], git_commit(SHA, "earlier")]
    assert signed(client, rid, event, event="pull_request").status_code == 200
    pr, = client.get(BASE + "/pulls").json()
    assert len(pr["commit_ids"]) == 2
    assert client.get(BASE + "/commits/" + str(pr["commit_ids"][-1])).json()["commit_sha"] == NEXT
