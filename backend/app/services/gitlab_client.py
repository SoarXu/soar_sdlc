"""GitLab REST v4 adapter. Keep project IDs and project-local MR IIDs distinct."""
from time import sleep
from urllib.parse import quote

from fastapi import HTTPException

from app.services.git_client import GitClient, check_sha


def _items(data):
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise HTTPException(502, "GitLab 列表响应异常")
    return data


def _project_path(value):
    if (not isinstance(value, str) or "/" not in value or "\\" in value
            or any(part in {"", ".", ".."} for part in value.split("/"))
            or any(c.isspace() or ord(c) < 32 for c in value)):
        raise HTTPException(502, "GitLab 项目路径无效")
    return value


def _commit(data):
    sha = check_sha(data.get("id"))
    author = {"name": data.get("author_name"), "email": data.get("author_email"),
              "date": data.get("committed_date") or data.get("authored_date")}
    result = {"sha": sha, "commit": {"message": data.get("message") or data.get("title") or "",
                                     "author": author, "committer": {"name": data.get("committer_name")}}}
    if isinstance(data.get("parent_ids"), list):
        result["parents"] = [{"sha": parent} for parent in data["parent_ids"]]
    return result


def _mr(data):
    if not isinstance(data, dict) or type(data.get("iid")) is not int or data["iid"] <= 0:
        raise HTTPException(502, "GitLab 未返回有效的合并请求编号")
    refs = data.get("diff_refs") or {}
    sha = data.get("sha") or refs.get("head_sha")
    if refs.get("head_sha") and refs["head_sha"] != sha:
        raise HTTPException(409, "GitLab 正在更新合并请求的差异，请稍后重新同步")
    state = data.get("state")
    merged = state == "merged"
    actor = data.get("merge_user") or data.get("merged_by") or {}
    status = data.get("detailed_merge_status") or data.get("merge_status")
    return {
        "number": data["iid"], "title": data.get("title"), "merged": merged,
        "state": "open" if state in {"opened", "reopened"} else "closed",
        "draft": bool(data.get("draft") or data.get("work_in_progress")),
        "mergeable": status in {"mergeable", "can_be_merged"} and not data.get("has_conflicts"),
        "head": {"sha": sha, "ref": data.get("source_branch"), "repo_id": data.get("source_project_id")},
        "base": {"ref": data.get("target_branch"), "repo_id": data.get("target_project_id")},
        "merge_base": refs.get("base_sha"),
        "merge_commit_sha": (data.get("merge_commit_sha") or data.get("squash_commit_sha")) if merged else None,
        "merged_by": {"full_name": actor.get("name"), "login": actor.get("username")} if actor else None,
    }


def _patch(file):
    if file.get("too_large") or file.get("collapsed"):
        raise HTTPException(422, "GitLab 未返回完整差异，请在远端查看大文件")
    before, after = file.get("old_path"), file.get("new_path")
    if not before or not after:
        raise HTTPException(502, "GitLab 文件差异缺少路径")
    diff = file.get("diff") or ""
    if diff.startswith("diff --git "):
        return diff.rstrip("\n") + "\n"
    title = f"diff --git a/{before} b/{after}\n"
    if not diff.startswith("--- "):
        old = "/dev/null" if file.get("new_file") else "a/" + before
        new = "/dev/null" if file.get("deleted_file") else "b/" + after
        title += f"--- {old}\n+++ {new}\n"
    return title + (diff.rstrip("\n") or "GitLab 未提供此文件的文本差异") + "\n"


class GitLabClient(GitClient):
    provider = "gitlab"
    label = "GitLab"
    api_path = "/api/v4"
    _verified = None

    @staticmethod
    def token_header(token):
        return {"PRIVATE-TOKEN": token}

    @staticmethod
    def pagination(page, limit):
        return {"page": page, "per_page": limit}

    def _project(self, name):
        # Use numeric IDs after verifying the canonical path. This also supports
        # subgroups on reverse proxies that do not preserve encoded slashes.
        if not self._verified or self._verified["full_name"] != name:
            raise HTTPException(409, "请先核对 GitLab 项目身份")
        return f"/projects/{self._verified['id']}"

    def summary(self, data):
        path = _project_path(data.get("path_with_namespace"))
        if type(data.get("id")) is not int or data["id"] <= 0:
            raise HTTPException(502, "GitLab 项目编号无效")
        return {"id": data["id"], "full_name": path, "default_branch": data.get("default_branch") or "main",
                "repository_url": self.root + "/" + quote(path), "archived": bool(data.get("archived"))}

    def repositories(self, page):
        params = {"membership": "true", "order_by": "id", "sort": "asc", **self.pagination(page, 50)}
        return [self.summary(row) for row in _items(self.call("/projects", params=params))]

    def repository(self, remote_id):
        result = self.call(f"/projects/{int(remote_id)}")
        if not isinstance(result, dict) or result.get("id") != remote_id:
            raise HTTPException(409, "GitLab 项目编号与接入记录不一致")
        self._verified = self.summary(result)
        return self._verified

    def create_repository(self, options):
        owner = options.organization or self.username
        if not owner or len(owner + "/" + options.name) > 150:
            raise HTTPException(422, "命名空间和仓库名称合计不能超过 150 个字符")
        data = {"name": options.name, "path": options.name, "description": options.description,
                "visibility": "private" if options.private else "public", "initialize_with_readme": True}
        if options.organization:
            group = self.call("/groups/" + quote(options.organization, safe=""))
            if (not isinstance(group, dict) or type(group.get("id")) is not int
                    or (group.get("full_path") or "").casefold() != owner.casefold()):
                raise HTTPException(409, "GitLab 群组与指定路径不一致")
            data["namespace_id"] = group["id"]
        created = self.call("/projects", data=data, timeout=20)
        if not isinstance(created, dict):
            raise HTTPException(502, "请核对 GitLab 项目创建结果后导入")
        result = self.summary(created)
        if result["full_name"].casefold() != (owner + "/" + options.name).casefold():
            raise HTTPException(409, "GitLab 项目路径与请求不一致，请核对后导入")
        return result

    def install_hook(self, name, hook_id, url, secret):
        if hook_id:
            return hook_id
        path = self._project(name) + "/hooks"
        for page in range(1, 21):
            hooks = _items(self.call(path, params=self.pagination(page, 50)))
            if any(h.get("url") == url for h in hooks):
                raise HTTPException(409, "GitLab 已有相同的回调地址，请检查其事件类型和密钥")
            if len(hooks) < 50:
                break
        else:
            raise HTTPException(409, "Webhook 数量过多，请在 GitLab 核对后手动配置")
        result = self.call(path, data={"url": url, "token": secret, "push_events": True,
                                      "merge_requests_events": True, "enable_ssl_verification": True})
        if not isinstance(result, dict) or type(result.get("id")) is not int or result["id"] <= 0:
            raise HTTPException(502, "未获得有效的 Webhook 编号，请在 GitLab 核对安装结果")
        return result["id"]

    def branches_path(self, name):
        return self._project(name) + "/repository/branches"

    def verify_code_access(self, name):
        # Guests can read project metadata without being allowed to read Git data.
        _items(self.call(self.branches_path(name), params=self.pagination(1, 1)))

    def branch_data(self, name, source):
        return {"branch": name, "ref": source}

    def commit_url(self, name, sha):
        return self.root + "/" + quote(_project_path(name)) + "/-/commit/" + check_sha(sha)

    def commits(self, name, branch, page, limit):
        rows = self.call(self._project(name) + "/repository/commits",
                         params={"ref_name": branch, **self.pagination(page, limit)})
        return [_commit(row) for row in _items(rows)]

    def commit(self, name, sha):
        data = self.call(self._project(name) + "/repository/commits/" + check_sha(sha), params={"stats": "false"})
        if not isinstance(data, dict) or data.get("id") != sha:
            raise HTTPException(409, "GitLab 提交编号与请求不一致")
        return _commit(data)

    def push_commits(self, name, data):
        """Recover a truncated push from immutable SHAs, never from a moving branch tip."""
        rows, total = data["commits"], data["total"]
        if total == len(rows):
            return [self.commit(name, row["id"]) for row in rows]
        before, after = data["before"], data["after"]
        if not before or not after:
            raise HTTPException(409, "GitLab 推送缺少比较范围，请手动同步")
        if not before.strip("0"):
            commits = list(reversed(self.commits(name, after, 1, total)))
        else:
            result = self.call(self._project(name) + "/repository/compare", timeout=15,
                               params={"from": before, "to": after, "straight": "true"})
            if not isinstance(result, dict) or result.get("compare_timeout"):
                raise HTTPException(409, "GitLab 无法完整比较推送范围，请分批同步")
            commits = [_commit(row) for row in _items(result.get("commits"))]
        shas = {commit["sha"] for commit in commits}
        if (len(shas) != total or len(commits) != total or after not in shas
                or not all(row["id"] in shas for row in rows)):
            raise HTTPException(409, "GitLab 返回的推送范围不完整，请分批同步")
        return commits

    def diff(self, name, sha):
        path = f"{self._project(name)}/repository/commits/{check_sha(sha)}/diff"
        chunks, size = [], 0
        for page in range(1, 21):
            files = _items(self.call(path, params={"unidiff": "true", **self.pagination(page, 100)}))
            for file in files:
                piece = _patch(file)
                size += len(piece.encode())
                if size > 1_048_576:
                    raise HTTPException(422, "提交差异超过 1 MiB，请在 GitLab 中查看")
                chunks.append(piece)
            if len(files) < 100:
                return "".join(chunks)
        raise HTTPException(422, "提交文件过多，请在 GitLab 中查看")

    def tree(self, name, sha, recursive):
        rows = []
        for page in range(1, 21):
            result = _items(self.call(self._project(name) + "/repository/tree", params={
                "ref": check_sha(sha), "recursive": str(recursive).lower(), **self.pagination(page, 100)}))
            rows.extend(dict(item, sha=item.get("id")) for item in result)
            if len(result) < 100:
                return {"tree": rows, "sha": sha, "truncated": False}
        raise HTTPException(422, "GitLab 目录过大，无法核实合并内容")

    def commit_pull(self, name, sha):
        rows = _items(self.call(f"{self._project(name)}/repository/commits/{check_sha(sha)}/merge_requests"))
        for row in rows:
            if row.get("state") == "merged" and row.get("merge_commit_sha") == sha:
                return self.pull(name, int(row["iid"]))
        return {}

    def pulls(self, name, page):
        rows = self.call(self._project(name) + "/merge_requests",
                         params={"state": "all", "scope": "all", "with_merge_status_recheck": "true",
                                 "order_by": "updated_at", **self.pagination(page, 10)})
        return [_mr(row) for row in _items(rows)]

    def pull(self, name, number):
        data = _mr(self.call(f"{self._project(name)}/merge_requests/{int(number)}"))
        if data["number"] != number:
            raise HTTPException(409, "GitLab 合并请求编号不一致")
        return data

    def pull_commits(self, name, number, page):
        rows = self.call(f"{self._project(name)}/merge_requests/{int(number)}/commits",
                         params=self.pagination(page, 50))
        return [_commit(row) for row in _items(rows)]

    def pull_diff(self, name, number):
        return self.call(f"{self._project(name)}/merge_requests/{int(number)}/raw_diffs", raw=True, timeout=12)

    def create_pull(self, name, data):
        result = self.call(self._project(name) + "/merge_requests", timeout=30, data={
            "source_branch": data.head, "target_branch": data.base, "title": data.title, "description": data.body})
        created = _mr(result)
        number = created["number"]
        # GitLab populates the initial diff asynchronously. Never replay the POST.
        for delay in (0, 0.3, 0.8):
            if created["head"]["sha"]:
                break
            if delay:
                sleep(delay)
            created = self.pull(name, number)
        if not created["head"]["sha"]:
            raise HTTPException(409, f"GitLab 已创建合并请求 !{number}，正在计算差异，请稍后同步，勿重复创建")
        if created["head"]["ref"] != data.head or created["base"]["ref"] != data.base:
            raise HTTPException(409, f"GitLab 合并请求 !{number} 分支已变化，请同步后核对")
        return created

    def merge_pull(self, name, number, sha):
        result = self.call(f"{self._project(name)}/merge_requests/{int(number)}/merge",
                           method="PUT", timeout=30, data={"sha": check_sha(sha)})
        merged = _mr(result)
        for delay in (0, 0.3, 0.8):
            if merged["number"] == number and merged["merged"] and merged["merge_commit_sha"]:
                return merged
            if delay:
                sleep(delay)
            merged = self.pull(name, number)
        if not merged["merged"] or not merged["merge_commit_sha"]:
            raise HTTPException(409, "GitLab 尚未确认合并结果，请稍后同步合并请求")
        return merged

    def publish_status(self, name, sha, target, branch, status):
        state = {"failure": "failed", "checking": "running"}.get(status, status)
        self.call(f"{self._project(name)}/statuses/{check_sha(sha)}", data={
            "state": state, "name": "SDLC/" + target, "ref": branch, "description": "SDLC review and CI: " + status})
