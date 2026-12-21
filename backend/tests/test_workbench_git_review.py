"""Both manual entry points must use the same set of commits and review round."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app.db.session import SessionLocal
from app.models.devops import DevopsCommit, DevopsCommitLink, WorkItemReviewRound
from app.models.devops_integration import DeliveryAction
from app.models.user import User
from test_configured_work_item_review_api import _configured_item, _headers
from test_repository_integration import BASE, LINKS, NEXT, OUTSIDE, SHA, git_remote, push, repo_link, signed


def _linked(client, remote, kind, shas=(SHA,)):
    item = _configured_item(kind)
    rid = repo_link(client, remote, item)
    for sha in shas:
        assert signed(client, rid, push(sha, "manual association"), delivery=sha).status_code == 200
    commits = client.get(BASE + "/commits").json()[::-1]
    for commit in commits:
        link = {"object_type": kind, "object_id": item["id"]}
        assert client.post(f"{BASE}/commits/{commit['id']}/links", json=link).status_code == 200
    return item, rid, [c["id"] for c in commits], f"{BASE}/work-item-reviews/{kind}/{item['id']}"


@pytest.mark.parametrize(("kind", "decision"), [("requirement", "approve"), ("task", "reject"), ("bug", "approve")])
def test_workbench_review_captures_linked_diff_and_syncs_both_entry_points(client, git_remote, kind, decision):
    item, _, ids, path = _linked(client, git_remote, kind)
    developer, reviewer = _headers(item["developer"]), _headers(item["reviewer"])
    assert client.post(path + "/submit", headers=OUTSIDE).status_code == 403
    opened = client.post(path + "/submit", headers=developer)
    assert opened.status_code == 200, opened.text
    review = opened.json()
    assert review["latest_commit_id"] == ids[0]
    assert review["reviewer_id"] == item["reviewer_id"]
    assert client.get(path + "/context", headers=developer).status_code == 403
    context = client.get(path + "/context", headers=reviewer).json()
    assert context["review_round"]["id"] == review["id"]
    assert context["has_diff"] and "+added 11111111" in context["diff_text"]
    assert [c["id"] for c in context["commits"]] == ids
    commit, = client.get(BASE + "/commits", headers=developer).json()
    assert commit["review_status"] == commit["links"][0]["review_status"] == "pending"
    retry = client.post(path + "/submit", json={"commit_ids": ids}, headers=developer)
    assert retry.status_code == 200 and retry.json()["id"] == review["id"]
    with SessionLocal() as db:
        assert db.get(item["model"], item["id"]).current_state_id == item["review_state_id"]
        assert db.query(WorkItemReviewRound).filter_by(object_type=kind, object_id=item["id"]).count() == 1
        audit = db.query(DeliveryAction).filter_by(action="review.submit", project_id=item["project_id"]).one()
        assert audit.details["commit_ids"] == ids
    result = client.post(f"{BASE}/work-item-reviews/{review['id']}/decision", headers=reviewer,
                         json={"decision": decision, "remark": "checked", "expected_commit_id": ids[0]})
    assert result.status_code == 200, result.text
    commit, = client.get(BASE + "/commits", headers=developer).json()
    assert commit["review_status"] == commit["links"][0]["review_status"] == result.json()["status"]
    assert not client.get(BASE + "/work-item-reviews", headers=reviewer).json()


def test_workbench_review_snapshots_multiple_commits_and_leaves_later_push_for_next_round(client, git_remote):
    item, rid, ids, path = _linked(client, git_remote, "task", (SHA, NEXT))
    developer, reviewer = _headers(item["developer"]), _headers(item["reviewer"])
    opened = client.post(path + "/submit", headers=developer).json()
    assert opened["latest_commit_id"] == ids[-1]
    assert signed(client, rid, push("3" * 40, f"TASK-{item['id']} later")).status_code == 200
    assert client.post(path + "/submit", headers=developer).json()["id"] == opened["id"]
    context = client.get(path + "/context", headers=reviewer).json()
    assert [c["id"] for c in context["commits"]] == ids
    assert [c["diff_text"].split()[-1] for c in context["commits"]] == [SHA[:8], NEXT[:8]]
    new, *previous = client.get(BASE + "/commits", headers=developer).json()
    assert new["links"][0]["review_status"] == "unsubmitted"
    assert new["links"][0]["active_review_id"] == opened["id"]
    assert all(c["review_status"] == "pending" for c in previous)
    assert client.post(path + "/submit", json={"commit_ids": [new["id"]]}, headers=developer).status_code == 409


def test_devops_selection_stays_exact_when_workbench_retries_and_when_rejected(client, git_remote):
    item, _, ids, path = _linked(client, git_remote, "task", (SHA, NEXT))
    developer, reviewer = _headers(item["developer"]), _headers(item["reviewer"])
    opened = client.post(path + "/submit", json={"commit_ids": ids[:1]}, headers=developer).json()
    assert client.post(path + "/submit", headers=developer).json()["id"] == opened["id"]
    context = client.get(path + "/context", headers=reviewer).json()
    assert [c["id"] for c in context["commits"]] == ids[:1]
    assert client.post(f"{BASE}/work-item-reviews/{opened['id']}/decision", headers=reviewer,
                       json={"decision": "reject", "remark": "fix"}).status_code == 200
    # This test workflow ends at a separate state. Return it to the developer for resubmission.
    with SessionLocal() as db:
        task = db.get(item["model"], item["id"])
        task.current_state_id = item["from_state_id"]
        task.owner_id = db.query(User.id).filter_by(username=item["developer"]).scalar()
        db.commit()
    again = client.post(path + "/submit", headers=developer).json()
    assert again["id"] != opened["id"]
    assert [c["id"] for c in client.get(path + "/context", headers=reviewer).json()["commits"]] == ids


def test_workbench_review_excludes_deleted_disabled_and_cross_project_history(client, git_remote):
    item, rid, ids, path = _linked(client, git_remote, "task", (SHA, NEXT))
    other = _configured_item("task")
    with SessionLocal() as db:
        db.get(DevopsCommit, ids[0]).deleted = 1
        db.add(DevopsCommitLink(commit_id=ids[-1], object_type="task", object_id=other["id"]))
        db.commit()
    other_path = f"{BASE}/work-item-reviews/task/{other['id']}"
    assert client.post(other_path + "/submit", headers=_headers(other["developer"])).json()["latest_commit_id"] is None
    assert client.patch(f"{LINKS}/{rid}", json={"enabled": False}).status_code == 200
    assert client.post(path + "/submit", headers=_headers(item["developer"])).json()["latest_commit_id"] is None
    assert client.get(path + "/context", headers=_headers(item["reviewer"])).json()["commits"] == []


def test_old_empty_workbench_round_recovers_only_preexisting_links_on_authorized_open(client, git_remote):
    item, _, ids, path = _linked(client, git_remote, "requirement", (SHA, NEXT))
    with SessionLocal() as db:
        requirement = db.get(item["model"], item["id"])
        requirement.current_state_id = item["review_state_id"]
        requirement.owner_id = item["reviewer_id"]
        old = WorkItemReviewRound(object_type="requirement", object_id=item["id"], reviewer_id=item["reviewer_id"],
                                  status="open", active_key="open")
        db.add(old)
        db.flush()
        original = old.id
        later = db.query(DevopsCommitLink).filter_by(commit_id=ids[-1]).one()
        later.create_time = old.create_time + timedelta(seconds=10)
        db.commit()
    assert client.get(path + "/context", headers=_headers(item["developer"])).status_code == 403
    with SessionLocal() as db:
        assert db.get(WorkItemReviewRound, original).latest_commit_id is None
    reviewer = _headers(item["reviewer"])
    for _ in range(2):
        current = client.get(path + "/context", headers=reviewer).json()
        assert current["review_round"]["id"] == original
        assert [c["id"] for c in current["commits"]] == ids[:1]
        assert current["has_diff"]
    assert client.post(f"{BASE}/work-item-reviews/{original}/decision", headers=reviewer,
                       json={"decision": "approve", "expected_commit_id": None}).status_code == 409
    assert client.get(f"{BASE}/commits/{ids[0]}").json()["review_status"] == "pending"
    assert client.get(f"{BASE}/commits/{ids[1]}").json()["review_status"] == "unsubmitted"


def test_intentionally_empty_round_never_picks_up_later_links(client, git_remote):
    item = _configured_item("task")
    rid = repo_link(client, git_remote, item)
    path = f"{BASE}/work-item-reviews/task/{item['id']}"
    review = client.post(path + "/submit", headers=_headers(item["developer"])).json()
    assert review["latest_commit_id"] is None
    assert signed(client, rid, push(SHA, f"TASK-{item['id']} late push")).status_code == 200
    context = client.get(path + "/context", headers=_headers(item["reviewer"])).json()
    assert context["commits"] == []
    assert context["review_round"]["id"] == review["id"]


def test_simultaneous_submissions_create_only_one_round_and_snapshot(client, git_remote):
    item, _, ids, path = _linked(client, git_remote, "task")
    barrier = Barrier(2)

    def send(body):
        barrier.wait(timeout=5)
        return client.post(path + "/submit", headers=_headers(item["developer"]), json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [None, {"commit_ids": ids}]))
    assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
    assert results[0].json()["id"] == results[1].json()["id"]
    with SessionLocal() as db:
        assert db.query(DeliveryAction).filter_by(action="review.submit", project_id=item["project_id"]).count() == 1
