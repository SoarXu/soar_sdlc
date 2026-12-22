"""A verified Gitea integration commit is a build target, not a second implementation."""
import pytest

from app.db.session import SessionLocal
from app.models.devops import DevopsCommit, DevopsCommitLink, WorkItemReviewRound
from app.models.task import Task
from app.services.review_commit_service import round_commit_ids
from test_configured_work_item_review_api import _configured_item, _headers
from test_pull_request_delivery import pull
from test_repository_integration import BASE, LINKS, SHA, NEXT, git_remote, git_commit, repo_link, signed, push


def tree(sha, **files):
    entries = [{"path": name, "type": "blob", "mode": "100644", "sha": value * 40} for name, value in files.items()]
    return {"sha": sha, "tree": entries, "truncated": False, "total_count": len(entries)}


def merged_pull(remote, task):
    event = pull(remote, task, merged=True)
    pr = event["pull_request"]
    pr["merge_base"] = NEXT
    merge = pr["merge_commit_sha"]
    message = f"Merge pull request 'TASK-{task['id']} order totals' (#5) from feature/totals into main"
    remote.commits[merge] = {**git_commit(merge, message), "parents": [{"sha": NEXT}, {"sha": SHA}]}
    remote.trees = {NEXT: tree(NEXT, orders="a"), SHA: tree(SHA, orders="b"), merge: tree(merge, orders="b")}
    return event, merge, message


def test_merge_keeps_pr_trace_and_diff_but_cannot_link_or_submit_again(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, message = merged_pull(git_remote, task)
    assert signed(client, rid, event, event="pull_request").status_code == 200
    ref = {"object_type": "task", "object_id": task["id"]}
    pr, = client.get(BASE + "/pulls").json()
    assert pr["links"] == [ref] and pr["merge_sha"] == merge
    commits = {c["commit_sha"]: c for c in client.get(BASE + "/commits").json()}
    source, landed = commits[SHA], commits[merge]
    assert source["review_status"] == "unsubmitted" and pr["commit_ids"] == [source["id"]]
    assert landed["links"] == [] and landed["review_status"] == "not_required"
    path = f"{BASE}/commits/{landed['id']}"
    detail = client.get(path).json()
    assert detail["links"] == [] and detail["review_status"] == "not_required" and "+added" in detail["diff_text"]
    assert client.get(path + "/link-options", params={"object_type": "task"}).status_code == 409
    assert client.post(path + "/links", json=ref).status_code == 409
    assert client.post(path + "/reviewed", json={}).status_code == 409
    assert client.get(BASE + "/commits", params=ref).json() == [source]
    trace = client.get(f"{BASE}/delivery/{task['project_id']}", params=ref).json()["trace"]
    assert {c["commit_sha"] for c in trace} == {SHA, merge}
    assert all(c["pulls"][0]["number"] == 5 for c in trace)
    with SessionLocal() as db:
        iteration = db.get(Task, task["id"]).iteration_id
    path_by_project = f"{BASE}/delivery/{task['project_id']}"
    by_iteration = client.get(path_by_project, params={"iteration_id": iteration}).json()["trace"]
    assert {c["commit_sha"] for c in by_iteration} == {SHA, merge}
    assert not client.get(path_by_project, params={"iteration_id": 0}).json()["trace"]
    # Push replay and a sync on a branch containing an item key cannot restore a direct link.
    assert signed(client, rid, push(merge, message, "main"), delivery="replay").status_code == 200
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": f"feature/TASK-{task['id']}"}).status_code == 200
    assert client.get(path).json()["links"] == []
    submit = f"{BASE}/work-item-reviews/task/{task['id']}/submit"
    developer = _headers(task["developer"])
    assert client.post(submit, json={"commit_ids": [source["id"], landed["id"]]}, headers=developer).status_code == 409
    review = client.post(submit, headers=developer)
    assert review.status_code == 200, review.text
    with SessionLocal() as db:
        assert not db.query(DevopsCommitLink).filter_by(commit_id=landed["id"]).first()
        assert round_commit_ids(db, db.get(WorkItemReviewRound, review.json()["id"])) == [source["id"]]


def test_push_before_pr_identifies_the_merge_and_preserves_the_source(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, message = merged_pull(git_remote, task)
    assert signed(client, rid, push(merge, message, "main")).status_code == 200
    landed, = client.get(BASE + "/commits").json()
    assert landed["review_status"] == "not_required" and not landed["links"]
    assert signed(client, rid, event, event="pull_request", delivery="closed").status_code == 200
    assert len(client.get(BASE + "/commits").json()) == 2
    assert client.get(BASE + "/pulls").json()[0]["links"][0]["object_id"] == task["id"]


@pytest.mark.parametrize("case", ["squash", "manual-edit", "truncated", "wrong-tree", "missing-tree", "fast-forward"])
def test_implementation_or_uncertain_merge_remains_reviewable(client, git_remote, case):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, _ = merged_pull(git_remote, task)
    if case == "squash":
        git_remote.commits[merge]["parents"].pop()
    elif case == "manual-edit":
        git_remote.trees[merge] = tree(merge, orders="c")
    elif case == "truncated":
        git_remote.trees[merge]["truncated"] = True
    elif case == "wrong-tree":
        git_remote.trees[merge]["sha"] = SHA
    elif case == "missing-tree":
        del git_remote.trees[merge]
    else:
        event["pull_request"]["merge_commit_sha"] = merge = SHA
    assert signed(client, rid, event, event="pull_request").status_code == 200
    landed = next(c for c in client.get(BASE + "/commits").json() if c["commit_sha"] == merge)
    assert landed["review_status"] == "unsubmitted" and landed["links"][0]["object_id"] == task["id"]


def test_resync_corrects_historical_links_and_preserves_approved_review(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, message = merged_pull(git_remote, task)
    # An older push had no usable PR metadata yet.
    git_remote.pulls = []
    assert signed(client, rid, push(merge, message, "main")).status_code == 200
    row, = client.get(BASE + "/commits").json()
    assert row["review_status"] == "unsubmitted"
    submit = f"{BASE}/work-item-reviews/task/{task['id']}/submit"
    review = client.post(submit, json={"commit_ids": [row["id"]]}, headers=_headers(task["developer"])).json()
    assert client.post(f"{BASE}/work-item-reviews/{review['id']}/decision",
                       json={"decision": "approve"}, headers=_headers(task["reviewer"])).status_code == 200
    git_remote.pulls = [event["pull_request"]]
    for _ in range(2):
        assert client.post(f"{LINKS}/{rid}/pulls/sync").status_code == 200
        detail = client.get(f"{BASE}/commits/{row['id']}").json()
        assert detail["links"] == [] and detail["review_status"] == "not_required"
    with SessionLocal() as db:
        historical = db.get(WorkItemReviewRound, review["id"])
        assert historical.status == "approved" and round_commit_ids(db, historical) == [row["id"]]
        assert db.get(DevopsCommit, row["id"]).review_status == "approved"


@pytest.mark.parametrize("extra_change", [False, True])
def test_diverged_target_allows_unrelated_files_but_not_extra_edits(client, git_remote, extra_change):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    _, merge, _ = merged_pull(git_remote, task)
    target = "4" * 40
    git_remote.commits[merge]["parents"][0]["sha"] = target
    git_remote.trees[target] = tree(target, orders="a", other="d")
    git_remote.trees[merge] = tree(merge, orders="b", other="e" if extra_change else "d")
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": "main"}).status_code == 200
    landed = next(c for c in client.get(BASE + "/commits").json() if c["commit_sha"] == merge)
    assert landed["review_status"] == ("unsubmitted" if extra_change else "not_required")


def test_a_later_pr_keeps_the_merge_in_history_but_reviews_only_the_new_change(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, _ = merged_pull(git_remote, task)
    assert signed(client, rid, event, event="pull_request").status_code == 200
    tip = "4" * 40
    later = pull(git_remote, task, tip)
    later["pull_request"]["number"] = 6
    git_remote.pull_commits = [git_remote.commits[merge], git_remote.commits[tip]]
    assert signed(client, rid, later, event="pull_request", delivery="next").status_code == 200
    pr = next(p for p in client.get(BASE + "/pulls").json() if p["number"] == 6)
    assert len(pr["commit_ids"]) == 2 and pr["gate"]["reviews"] == ["unsubmitted"]
    response = client.post(f"{BASE}/pulls/{pr['id']}/submit", json={"head_sha": tip},
                           headers=_headers(task["developer"]))
    assert response.status_code == 200, response.text
    review, = client.get(BASE + "/work-item-reviews", headers=_headers(task["reviewer"])).json()
    with SessionLocal() as db:
        assert round_commit_ids(db, db.get(WorkItemReviewRound, review["id"])) == [pr["commit_ids"][-1]]
    assert client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", json={"decision": "approve"},
                       headers=_headers(task["reviewer"])).status_code == 200
    updated = next(p for p in client.get(BASE + "/pulls").json() if p["number"] == 6)
    assert updated["gate"]["review_passed"]
