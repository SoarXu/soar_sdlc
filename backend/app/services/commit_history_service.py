"""Optional fields common to commit APIs and push events."""
from fastapi import HTTPException

from app.services.gitea_client import check_sha


def apply_git_metadata(commit, item):
    if (item.get("sha") or item.get("id")) != commit.commit_sha:
        return
    info = item.get("commit") or item
    committer = info.get("committer") if isinstance(info, dict) else None
    name = committer.get("name") if isinstance(committer, dict) else None
    if isinstance(name, str) and name.strip():
        commit.committer_name = name.strip()[:150]
    parents = item.get("parents", item.get("parent_ids"))
    if not isinstance(parents, list):
        return
    try:
        shas = [check_sha(p.get("sha") if isinstance(p, dict) else p) for p in parents]
    except HTTPException:
        return
    # Null means unknown. Only an explicit empty list establishes a root.
    if commit.commit_sha not in shas and len(shas) == len(set(shas)):
        commit.parent_shas = shas
