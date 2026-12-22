"""Verify that landing a Gitea PR introduced no changes beyond its source."""
from fastapi import HTTPException

from app.services.gitea_client import check_sha, repo_path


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


def verified_merge_only(client, link, item, *, pull=None):
    """Missing or ambiguous evidence must leave the commit eligible for review."""
    try:
        sha = check_sha(item.get("sha") or item.get("id"))
        path = repo_path(link.full_name)
        if "parents" not in item:
            # Push payloads omit parents. A title is only a hint to fetch evidence.
            message = (item.get("commit") or item).get("message") or ""
            if pull is not None or not message.lower().startswith("merge "):
                return False
            item = client.call(f"{path}/git/commits/{sha}")
        parents = item.get("parents")
        if item.get("sha") != sha or not isinstance(parents, list) or len(parents) != 2:
            return False
        first, second = (check_sha(parent["sha"]) for parent in parents)
        if pull is None:
            pull = client.call(f"{path}/commits/{sha}/pull")
        if (pull.get("merged") is not True or pull.get("merge_commit_sha") != sha
                or any(branch_repo(pull[side]) != link.remote_id for side in ("head", "base"))):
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
