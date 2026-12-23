"""Commit graph data is taken from Git, independent of the review workflow."""
import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from test_configured_work_item_review_api import _configured_item
from test_merge_only_commits import merged_pull
from test_repository_integration import BASE, LINKS, SHA, NEXT, OUTSIDE, git_remote, git_commit, push, repo_link, signed


def test_history_schema_preserves_existing_commits_and_unknown_parents():
    file = Path(__file__).parents[1] / "alembic/versions/20261223_001_commit_history.py"
    assert file.exists()
    spec = importlib.util.spec_from_file_location("commit_history", file)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261222_001"
    with sa.create_engine("sqlite://").begin() as db:
        db.exec_driver_sql("CREATE TABLE devops_commits (id INTEGER PRIMARY KEY, review_status VARCHAR(32))")
        db.exec_driver_sql("INSERT INTO devops_commits VALUES (1, 'approved')")
        migration.op = Operations(MigrationContext.configure(db))
        migration.upgrade()
        migration.upgrade()
        assert db.exec_driver_sql("SELECT review_status, parent_shas, committer_name, merge_info FROM devops_commits").one() == (
            "approved", None, None, None)
        migration.downgrade()
        assert db.exec_driver_sql("SELECT * FROM devops_commits").one() == (1, "approved")


def test_sync_keeps_real_parents_and_distinguishes_author_from_committer(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    root = {**git_commit(SHA, "root"), "parents": []}
    tip = {**git_commit(NEXT, "ordinary"), "parents": [{"sha": SHA}]}
    tip["commit"]["committer"] = {"name": "Integrator", "email": "private@example.org"}
    git_remote.commits = {NEXT: tip, SHA: root}
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": "main"}).status_code == 200
    before = len(git_remote.gets)
    rows = {r["commit_sha"]: r for r in client.get(BASE + "/commits").json()}
    assert rows[SHA]["parent_shas"] == []
    assert rows[NEXT]["parent_shas"] == [SHA]
    assert rows[NEXT]["author_name"] == "Example" and rows[NEXT]["committer_name"] == "Integrator"
    assert rows[NEXT]["merge_info"] is None and "private@example.org" not in str(rows)
    assert not client.get(BASE + "/commits", headers=OUTSIDE).json()
    assert len(git_remote.gets) == before
    # A push without complete metadata must not erase previously verified data.
    git_remote.commits.clear()
    assert signed(client, rid, push(NEXT, "ordinary")).status_code == 200
    detail = client.get(f"{BASE}/commits/{rows[NEXT]['id']}").json()
    assert detail["parent_shas"] == [SHA] and detail["committer_name"] == "Integrator"


def test_push_fetches_git_parents_and_leaves_unverified_history_unknown(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    git_remote.commits[NEXT] = {**git_commit(NEXT, "new"), "parents": [{"sha": SHA}]}
    assert signed(client, rid, push(NEXT, "new")).status_code == 200
    git_remote.commits[SHA] = {**git_commit(NEXT, "wrong"), "parents": []}
    assert signed(client, rid, push(SHA, "earlier"), delivery="wrong").status_code == 200
    rows = {r["commit_sha"]: r for r in client.get(BASE + "/commits").json()}
    assert rows[NEXT]["parent_shas"] == [SHA]
    assert rows[SHA]["parent_shas"] is None


def test_merge_records_actor_and_real_direction_without_reopening_review(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, _ = merged_pull(git_remote, task)
    pr = event["pull_request"]
    pr["user"] = {"login": "PR author"}
    pr["merged_by"] = {"login": "approver", "full_name": "Release Engineer", "email": "private@example.org"}
    git_remote.commits[merge]["commit"]["committer"] = {"name": "Git Robot"}
    assert signed(client, rid, event, event="pull_request").status_code == 200
    rows = {r["commit_sha"]: r for r in client.get(BASE + "/commits").json()}
    row = rows[merge]
    assert row["parent_shas"] == [NEXT, SHA]
    assert row["committer_name"] == "Git Robot"
    assert row["merge_info"] == {"number": 5, "head_branch": "feature/totals", "target_branch": "main",
                                 "title": pr["title"], "merged_by": "Release Engineer"}
    assert row["review_status"] == "not_required" and not row["links"]
    assert rows[SHA]["merge_info"] is None
    assert client.get(f"{BASE}/commits/{row['id']}").json()["merge_info"] == row["merge_info"]
    assert client.post(f"{LINKS}/{rid}/sync", json={"branch": "main"}).status_code == 200
    assert client.get(f"{BASE}/commits/{row['id']}").json()["merge_info"] == row["merge_info"]


def test_fast_forward_keeps_source_identity(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, _, _ = merged_pull(git_remote, task)
    event["pull_request"].update(merge_commit_sha=SHA, merged_by={"login": "release-admin"})
    git_remote.commits[SHA]["parents"] = [{"sha": NEXT}]
    assert signed(client, rid, event, event="pull_request").status_code == 200
    row, = client.get(BASE + "/commits").json()
    assert row["parent_shas"] == [NEXT] and row["merge_info"] is None
    assert row["author_name"] == "Example" and row["review_status"] == "unsubmitted"


def test_legacy_push_keeps_explicit_parent_ids_but_never_guesses_from_order(client):
    payload = {"project": {"id": 891, "name": "History"}, "ref": "refs/heads/main", "commits": [
        {"id": SHA, "author": {"name": "Jo"}, "parent_ids": ["not-a-sha"]},
        {"id": NEXT, "author": {"name": "Bo"}, "committer": {"name": "Si"}, "parent_ids": [SHA]},
        {"id": "3" * 40, "author": {"name": "Kim"}},
    ]}
    assert client.post(BASE + "/gitlab/webhook", json=payload).status_code == 200
    rows = {r["commit_sha"]: r for r in client.get(BASE + "/commits").json()}
    assert rows[NEXT]["parent_shas"] == [SHA] and rows[NEXT]["committer_name"] == "Si"
    assert rows[SHA]["parent_shas"] is None and rows["3" * 40]["parent_shas"] is None


def test_incomplete_sync_does_not_lose_merge_verification_or_break_the_batch(client, git_remote):
    task = _configured_item("task")
    rid = repo_link(client, git_remote, task)
    event, merge, message = merged_pull(git_remote, task)
    event["pull_request"]["merged_by"] = {"login": "integrator"}
    git_remote.commits[merge]["commit"]["committer"] = "unexpected"
    assert signed(client, rid, push(merge, message, "main")).status_code == 200
    row, = client.get(BASE + "/commits").json()
    assert row["merge_info"]["merged_by"] == "integrator"
    assert row["review_status"] == "not_required" and row["parent_shas"] == [NEXT, SHA]
