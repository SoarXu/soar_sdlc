"""Verify that landing a Gitea PR introduced no changes beyond its source."""
from fastapi import HTTPException

from app.services.commit_history_service import apply_git_metadata
from app.services.gitea_client import check_branch, check_sha, repo_path


def branch_repo(side):
    return (side.get("repo") or {}).get("id") or side.get("repo_id")


def _tree(client, path, sha, *, recursive):
    # Gitea may put the commit SHA in commit.tree.sha. Compare the actual Git
    # entries, including modes and binary files, instead of the rendered diff.
    result = client.call(f"{path}/git/trees/{sha}", params={"recursive": "true"} if recursive else None)
    rows = result["tree"]
    if (result.get("sha") != sha or not isinstance(rows, list) or result.get("truncated") is not False
            or result.get("total_count", len(rows)) != len(rows)):
        raise ValueError("Incomplete Git tree")
    entries = {}
    for row in rows:
        if recursive and row["type"] == "tree":
            continue
        name = row["path"]
        if not name or name in entries:
            raise ValueError("Invalid Git tree entry")
        entries[name] = (row["mode"], row["type"], check_sha(row["sha"]))
    return entries


def _changes(before, after):
    return {name: (before.get(name), after.get(name)) for name in before.keys() | after.keys()
            if before.get(name) != after.get(name)}


def _optional_record(client, path):
    # History enrichment is best-effort. It must never block ingestion or CI.
    try:
        result = client.call(path)
        return result if isinstance(result, dict) else {}
    except HTTPException:
        return {}


def history_records(client, link, item, *, pull=None, prior=None):
    """Share verified remote records between history and review classification."""
    sha = check_sha(item.get("sha") or item.get("id"))
    path = repo_path(link.full_name)
    if "parents" not in item and (not prior or prior.parent_shas is None):
        # Gitea push payloads don't include parents. Never assume the previous
        # commit in a push is the parent or assign a branch tip as a parent.
        detail = _optional_record(client, f"{path}/git/commits/{sha}")
        if detail.get("sha") == sha:
            item = detail
    parents = item.get("parents")
    if pull is None and isinstance(parents, list) and len(parents) > 1 and (
            not prior or not prior.merge_info or not prior.is_merge_only):
        pull = _optional_record(client, f"{path}/commits/{sha}/pull")
    # Gitea's PR list sometimes omits merged_by. Only the individual PR record
    # can identify who merged it. The person who opened the PR may be different.
    if (pull and pull.get("merged") and not pull.get("merged_by") and type(pull.get("number")) is int
            and not (prior and prior.merge_info and prior.merge_info.get("merged_by"))):
        detail = _optional_record(client, f"{path}/pulls/{pull['number']}")
        if detail.get("number") == pull["number"] and detail.get("merge_commit_sha") == sha:
            pull = detail
    return item, pull


def _matches_pull(link, sha, pull):
    return (pull and pull.get("merged") is True and pull.get("merge_commit_sha") == sha
            and all(branch_repo(pull[side]) == link.remote_id for side in ("head", "base")))


def apply_history(commit, link, item, pull=None):
    """Keep the PR actor separate from the author and Git committer."""
    if item.get("sha") != commit.commit_sha:
        return
    apply_git_metadata(commit, item)
    try:
        if not _matches_pull(link, commit.commit_sha, pull) or pull["head"]["sha"] == commit.commit_sha:
            return
        actor = pull.get("merged_by") or {}
        name = actor.get("full_name") or actor.get("login") or (commit.merge_info or {}).get("merged_by")
        commit.merge_info = {
            "number": int(pull["number"]), "title": (pull.get("title") or "")[:500],
            "head_branch": check_branch(pull["head"]["ref"]), "target_branch": check_branch(pull["base"]["ref"]),
            "merged_by": name[:150] if isinstance(name, str) else None,
        }
    except (HTTPException, KeyError, TypeError, ValueError, AttributeError):
        # Partial metadata cannot invalidate a previous successful sync.
        return


def verified_merge_only(client, link, item, *, pull=None):
    """Missing or ambiguous evidence must leave the commit eligible for review."""
    try:
        sha = check_sha(item.get("sha") or item.get("id"))
        path = repo_path(link.full_name)
        parents = item.get("parents")
        if item.get("sha") != sha or not isinstance(parents, list) or len(parents) != 2:
            return False
        first, second = (check_sha(parent["sha"]) for parent in parents)
        if not _matches_pull(link, sha, pull):
            return False
        head = check_sha(pull["head"]["sha"])
        base = check_sha(pull["merge_base"])
        if sha in {head, first, second} or first == second:
            return False
        if first == base:
            # Equal top-level tree entries also prove that all subtrees match.
            return _tree(client, path, sha, recursive=False) == _tree(client, path, head, recursive=False)
        # If the target advanced, it can have unrelated edits. Compare the two
        # sets of changes, so an additional conflict resolution stays reviewable.
        expected = _changes(_tree(client, path, base, recursive=True), _tree(client, path, head, recursive=True))
        actual = _changes(_tree(client, path, first, recursive=True), _tree(client, path, sha, recursive=True))
        return expected == actual
    except (HTTPException, KeyError, TypeError, ValueError, AttributeError):
        return False
