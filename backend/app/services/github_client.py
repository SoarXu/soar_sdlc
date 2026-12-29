"""GitHub REST API for github.com and GitHub Enterprise Server."""
import re
from time import sleep
from urllib.parse import quote, urlsplit

from fastapi import HTTPException

from app.services.git_client import GitClient, check_branch, check_sha, validated_root


def github_urls(base_url):
    """Return the REST and web roots. OAuth and HTML links use the web root."""
    root = validated_root(base_url)
    parsed = urlsplit(root)
    if parsed.hostname in {"api.github.com", "github.com"}:
        if parsed.path or parsed.port not in (None, 443):
            raise HTTPException(422, "GitHub.com 请使用 https://api.github.com，省略仓库路径")
        return "https://api.github.com", "https://github.com"
    if parsed.path not in ("", "/api/v3"):
        raise HTTPException(422, "GitHub Enterprise Server 请填写站点根地址或 /api/v3 地址")
    web = root.removesuffix("/api/v3")
    return web + "/api/v3", web


def _items(data):
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise HTTPException(502, "GitHub 列表响应异常")
    return data


def _name(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]+/[\w.-]+", value, re.ASCII)
            or value.split("/")[1] in {".", ".."}):
        raise HTTPException(502, "GitHub 仓库路径无效")
    return value


def _pull(data):
    if not isinstance(data, dict) or type(data.get("number")) is not int or data["number"] <= 0:
        raise HTTPException(502, "GitHub 未返回有效的合并请求编号")
    merged = data.get("merged") is True or bool(data.get("merged_at"))
    # While open, merge_commit_sha refers to GitHub's temporary test merge.
    return {"number": data["number"], "state": "closed" if merged else data.get("state"),
            "title": data.get("title"), "head": data.get("head"), "base": data.get("base"),
            "draft": bool(data.get("draft")), "merged": merged, "merged_by": data.get("merged_by"),
            "mergeable": data.get("mergeable") is True and data.get("mergeable_state") in
                         {None, "clean", "unstable", "has_hooks"},
            "merge_commit_sha": data.get("merge_commit_sha") if merged else None}


class GitHubClient(GitClient):
    provider = "github"
    label = "GitHub"
    api_path = ""

    def __init__(self, connection, **credentials):
        super().__init__(connection, **credentials)
        self.base, self.web = github_urls(self.root)
        self.headers.update({"Accept": "application/vnd.github+json", "User-Agent": "SDLC-DevOps"})
        self._verified = None
        self._tree_ids = {}

    @staticmethod
    def token_header(token):
        return {"Authorization": "Bearer " + token}

    @staticmethod
    def pagination(page, limit):
        return {"page": page, "per_page": limit}

    def _path(self, name):
        if not self._verified or self._verified["full_name"] != name:
            raise HTTPException(409, "请先核对 GitHub 仓库身份")
        return "/repos/" + name

    def summary(self, data):
        if not isinstance(data, dict) or type(data.get("id")) is not int or data["id"] <= 0:
            raise HTTPException(502, "GitHub 仓库编号无效")
        name = _name(data.get("full_name"))
        return {"id": data["id"], "full_name": name, "default_branch": data.get("default_branch") or "main",
                "repository_url": self.web + "/" + name, "archived": bool(data.get("archived") or data.get("disabled"))}

    def repositories(self, page):
        params = {"sort": "full_name", "direction": "asc", "affiliation": "owner,collaborator,organization_member",
                  **self.pagination(page, 50)}
        return [self.summary(repo) for repo in _items(self.call("/user/repos", params=params))]

    def repository(self, remote_id):
        repo = self.summary(self.call(f"/repositories/{int(remote_id)}"))
        if repo["id"] != remote_id:
            raise HTTPException(409, "GitHub 远端仓库编号不匹配")
        self._verified = repo
        return repo

    def verify_code_access(self, name):
        _items(self.call(self._path(name) + "/branches", params=self.pagination(1, 1)))

    def create_repository(self, options):
        owner = options.organization or self.username
        if not owner or not re.fullmatch(r"[A-Za-z0-9_-]{1,39}", owner):
            raise HTTPException(422, "请填写 GitHub 的组织登录名，省略仓库名称及路径")
        path = f"/orgs/{owner}/repos" if options.organization else "/user/repos"
        data = {"name": options.name, "description": options.description, "private": options.private, "auto_init": True}
        repo = self.summary(self.call(path, data=data, timeout=20))
        if repo["full_name"].casefold() != (owner + "/" + options.name).casefold():
            raise HTTPException(409, "GitHub 已创建的仓库与请求路径不一致，请核对后导入")
        return repo

    def install_hook(self, name, hook_id, url, secret):
        if hook_id:
            return hook_id
        path = self._path(name) + "/hooks"
        for page in range(1, 21):
            hooks = _items(self.call(path, params=self.pagination(page, 50)))
            if any((row.get("config") or {}).get("url") == url for row in hooks):
                raise HTTPException(409, "GitHub 已有此回调地址，请核对原 Webhook 的事件及密钥")
            if len(hooks) < 50:
                break
        else:
            raise HTTPException(409, "Webhook 数量过多，请在 GitHub 核实后手动配置")
        result = self.call(path, data={"name": "web", "active": True, "events": ["push", "pull_request"],
                                      "config": {"url": url, "content_type": "json", "secret": secret,
                                                 "insecure_ssl": "0"}})
        if not isinstance(result, dict) or type(result.get("id")) is not int or result["id"] <= 0:
            raise HTTPException(502, "未获得 GitHub Webhook 编号，请核对安装结果")
        return result["id"]

    def branches(self, name, page):
        rows = self.call(self._path(name) + "/branches", params=self.pagination(page, 50))
        return [{"name": row["name"], "protected": bool(row.get("protected")),
                 "commit": {"id": check_sha((row.get("commit") or {}).get("sha"))}} for row in _items(rows)]

    @staticmethod
    def _ref_sha(result, branch):
        if not isinstance(result, dict) or result.get("ref") != "refs/heads/" + branch:
            raise HTTPException(409, "GitHub 分支与请求不符，请刷新分支列表")
        obj = result.get("object") or {}
        if obj.get("type") != "commit":
            raise HTTPException(409, "GitHub 分支没有指向有效提交")
        return check_sha(obj.get("sha"))

    def create_branch(self, name, *, new_branch_name, old_branch_name):
        path = self._path(name) + "/git"
        target = path + "/ref/heads/" + quote(check_branch(new_branch_name))
        try:
            self.call(target)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            raise HTTPException(409, "GitHub 分支已存在，请刷新列表或更换名称")
        source = self.call(path + "/ref/heads/" + quote(check_branch(old_branch_name)))
        sha = self._ref_sha(source, old_branch_name)
        try:
            result = self.call(path + "/refs", data={"ref": "refs/heads/" + new_branch_name, "sha": sha}, timeout=30)
        except HTTPException as exc:
            if exc.status_code not in (502, 504):
                raise
            # A timeout might happen after the ref was created. Only re-read the exact target.
            try:
                result = self.call(target)
            except HTTPException:
                raise HTTPException(exc.status_code, "GitHub 分支创建结果待核对，请刷新后再操作") from None
        if self._ref_sha(result, new_branch_name) != sha:
            raise HTTPException(409, "GitHub 新分支提交与来源不符，请核对")
        return {"name": new_branch_name, "commit": {"id": sha}}

    def commit_url(self, name, sha):
        return self.web + "/" + _name(name) + "/commit/" + check_sha(sha)

    def commits(self, name, branch, page, limit):
        return _items(self.call(self._path(name) + "/commits", params={"sha": branch, **self.pagination(page, limit)}))

    def commit(self, name, sha):
        data = self.call(self._path(name) + "/commits/" + check_sha(sha), params=self.pagination(1, 1))
        if not isinstance(data, dict) or data.get("sha") != sha:
            raise HTTPException(409, "GitHub 提交与请求不一致")
        tree_id = ((data.get("commit") or {}).get("tree") or {}).get("sha")
        if tree_id:
            self._tree_ids[sha] = tree_id
        return data

    def push_commits(self, name, data):
        return [self.commit(name, row["id"]) for row in data["commits"]]

    def diff(self, name, sha):
        return self.call(self._path(name) + "/commits/" + check_sha(sha), raw=True,
                         accept="application/vnd.github.diff", timeout=12)

    def tree(self, name, sha, recursive):
        if sha not in self._tree_ids:
            self.commit(name, sha)
        tree_id = check_sha(self._tree_ids.get(sha))
        result = self.call(self._path(name) + "/git/trees/" + tree_id,
                           params={"recursive": "1"} if recursive else None)
        if not isinstance(result, dict) or result.get("sha") != tree_id:
            raise HTTPException(409, "GitHub 返回的目录与提交不一致")
        return {**result, "sha": sha}

    def merge_base(self, name, first, head):
        # GitHub PR base.sha moves with the target branch. Use the actual first parent instead.
        path = f"{self._path(name)}/compare/{check_sha(first)}...{check_sha(head)}"
        data = self.call(path, params=self.pagination(1, 1))
        return check_sha((data.get("merge_base_commit") or {}).get("sha"))

    def commit_pull(self, name, sha):
        rows = self.call(f"{self._path(name)}/commits/{check_sha(sha)}/pulls")
        for row in _items(rows):
            if row.get("merge_commit_sha") == sha and row.get("merged_at"):
                return self.pull(name, row["number"])
        return {}

    def pulls(self, name, page):
        rows = _items(self.call(self._path(name) + "/pulls", params={"state": "all", "sort": "updated",
                           "direction": "desc", **self.pagination(page, 10)}))
        # The list endpoint omits mergeability and merged_by. Verify each local PR.
        results = []
        for row in rows:
            repo = (row.get("head") or {}).get("repo") or {}
            if repo.get("id") == self._verified["id"]:
                results.append(self.pull(name, _pull(row)["number"]))
        return results

    def pull(self, name, number):
        path = f"{self._path(name)}/pulls/{int(number)}"
        # GitHub computes mergeability asynchronously. Retry only reads, never a write.
        for delay in (0, 0.25, 0.75):
            if delay:
                sleep(delay)
            data = self.call(path)
            result = _pull(data)
            if result["number"] != number:
                raise HTTPException(409, "GitHub 合并请求编号不一致")
            if result["state"] != "open" or data.get("mergeable") is not None:
                break
        return result

    def pull_commits(self, name, number, page):
        return _items(self.call(f"{self._path(name)}/pulls/{int(number)}/commits", params=self.pagination(page, 50)))

    def pull_diff(self, name, number):
        return self.call(f"{self._path(name)}/pulls/{int(number)}", raw=True,
                         accept="application/vnd.github.diff", timeout=12)

    def create_pull(self, name, data):
        created = _pull(self.call(self._path(name) + "/pulls", data=data.model_dump(), timeout=30))
        result = self.pull(name, created["number"])
        if (result.get("head") or {}).get("ref") != data.head or (result.get("base") or {}).get("ref") != data.base:
            raise HTTPException(409, "GitHub 合并请求的分支发生变化，请先同步")
        return result

    def merge_pull(self, name, number, sha):
        result = self.call(f"{self._path(name)}/pulls/{int(number)}/merge", method="PUT",
                           data={"sha": check_sha(sha)}, timeout=30)
        if not isinstance(result, dict) or result.get("merged") is not True or not result.get("sha"):
            raise HTTPException(409, "GitHub 未确认合并，请核对远端规则和最新状态")
        landed = check_sha(result["sha"])
        for delay in (0, 0.3, 0.8):
            if delay:
                sleep(delay)
            current = self.pull(name, number)
            if current["merged"] and current["merge_commit_sha"] == landed:
                return current
        raise HTTPException(409, "GitHub 已返回合并结果，请稍后同步并核实实际合并提交")

    def publish_status(self, name, sha, target, branch, status):
        self.call(f"{self._path(name)}/statuses/{check_sha(sha)}", data={
            "state": "pending" if status == "checking" else status, "context": "SDLC/" + target,
            "description": "SDLC review and CI: " + status})

    def workflow_runs(self, name, head_sha, page):
        data = self.call(self._path(name) + "/actions/runs",
                         params={"head_sha": check_sha(head_sha), **self.pagination(page, 30)})
        rows = _items(data.get("workflow_runs") if isinstance(data, dict) else None)
        return [{"id": row["id"], "name": row.get("name"), "head_sha": head_sha, "status": row.get("status"),
                 "conclusion": row.get("conclusion"), "url": f"{self.web}/{name}/actions/runs/{row['id']}"}
                for row in rows if row.get("head_sha") == head_sha and type(row.get("id")) is int and row["id"] > 0]
