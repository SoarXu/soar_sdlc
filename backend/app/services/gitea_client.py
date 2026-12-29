"""Gitea REST endpoints and provider-specific response handling."""
from urllib.parse import quote

from fastapi import HTTPException

from app.services.git_client import GitClient, check_sha


def repo_path(name):
    parts = name.split("/")
    if len(parts) != 2 or any(not p or p in {".", ".."} or "\\" in p for p in parts):
        raise HTTPException(422, "Gitea 仓库路径无效")
    return "/repos/" + "/".join(quote(p, safe="") for p in parts)


class GiteaClient(GitClient):
    provider = "gitea"
    label = "Gitea"
    api_path = "/api/v1"
    username = None

    @staticmethod
    def token_header(token):
        return {"Authorization": "token " + token}

    @staticmethod
    def pagination(page, limit):
        return {"page": page, "limit": limit}

    def branches_path(self, name):
        return repo_path(name) + "/branches"

    def branch_data(self, name, source):
        return {"new_branch_name": name, "old_branch_name": source}

    def create_repository(self, options):
        if "/" in options.organization or len(options.organization) > 40:
            raise HTTPException(422, "请填写有效的 Gitea 组织名称")
        path = f"/orgs/{quote(options.organization, safe='')}/repos" if options.organization else "/user/repos"
        result = self.call(path, data={"name": options.name, "description": options.description,
                                      "private": options.private, "auto_init": True}, timeout=15)
        if not isinstance(result, dict) or not isinstance(result.get("full_name"), str):
            raise HTTPException(502, "建仓响应异常，请先核对远端仓库再尝试导入")
        remote = self.summary(result)
        owner, name = remote["full_name"].split("/")
        if name.lower() != options.name.lower() or (options.organization and owner.lower() != options.organization.lower()):
            raise HTTPException(502, "建仓结果与请求不一致，请核对远端仓库")
        return remote

    def repository(self, remote_id):
        data = self.call(f"/repositories/{remote_id}")
        if not isinstance(data, dict) or data.get("id") != remote_id:
            raise HTTPException(409, "Gitea 仓库身份与接入记录不一致")
        return self.summary(data)

    def summary(self, data):
        name = data.get("full_name") or ""
        repo_path(name)
        if len(name) > 150 or not data.get("id"):
            raise HTTPException(422, "仓库名称过长或缺少仓库编号")
        return {"id": data["id"], "full_name": name, "default_branch": data.get("default_branch") or "main",
                "repository_url": self.base.removesuffix("/api/v1") + "/" + quote(name),
                "archived": bool(data.get("archived"))}

    def repositories(self, page):
        return [self.summary(row) for row in self.call("/user/repos", params={"limit": 50, "page": page})]

    def diff(self, name, sha):
        return self.call(f"{repo_path(name)}/git/commits/{check_sha(sha)}.diff", raw=True)

    def install_hook(self, name, hook_id, url, secret):
        path = repo_path(name) + "/hooks"
        payload = {"type": "gitea", "active": True, "events": ["push", "pull_request"],
                   "config": {"url": url, "content_type": "json", "secret": secret}}
        if hook_id:
            return hook_id
        # A duplicate callback would receive every push twice. Check before writing.
        for page in range(1, 21):
            hooks = self.call(path, params={"limit": 50, "page": page})
            if not isinstance(hooks, list) or any(not isinstance(h, dict) for h in hooks):
                raise HTTPException(502, "无法核对 Gitea 的 Webhook 列表，请检查远端配置")
            if any(isinstance(h.get("config"), dict) and h["config"].get("url") == url for h in hooks):
                raise HTTPException(409, "远端已有此回调地址，请检查现有 Webhook 的事件类型和密钥")
            if len(hooks) < 50:
                break
        else:
            raise HTTPException(409, "远端 Webhook 数量过多，请在 Gitea 中核对后手动配置")
        result = self.call(path, data=payload)
        created_id = result.get("id") if isinstance(result, dict) else None
        if type(created_id) is not int or created_id <= 0:
            raise HTTPException(502, "未获得有效的 Webhook 编号，请在 Gitea 核对安装结果")
        return created_id

    def commit_url(self, name, sha):
        return self.root + repo_path(name).removeprefix("/repos") + "/commit/" + check_sha(sha)

    def commits(self, name, branch, page, limit):
        return self.call(repo_path(name) + "/commits", params={"sha": branch, **self.pagination(page, limit)})

    def commit(self, name, sha):
        return self.call(f"{repo_path(name)}/git/commits/{check_sha(sha)}")

    def commit_pull(self, name, sha):
        return self.call(f"{repo_path(name)}/commits/{check_sha(sha)}/pull")

    def tree(self, name, sha, recursive):
        return self.call(f"{repo_path(name)}/git/trees/{check_sha(sha)}",
                         params={"recursive": "true"} if recursive else None)

    def pulls(self, name, page):
        return self.call(repo_path(name) + "/pulls", params={"state": "all", **self.pagination(page, 10)})

    def pull(self, name, number):
        return self.call(f"{repo_path(name)}/pulls/{number}")

    def pull_commits(self, name, number, page):
        return self.call(f"{repo_path(name)}/pulls/{number}/commits", params=self.pagination(page, 50))

    def pull_diff(self, name, number):
        return self.call(f"{repo_path(name)}/pulls/{number}.diff", raw=True, timeout=12)

    def create_pull(self, name, data):
        return self.call(repo_path(name) + "/pulls", data=data.model_dump(), timeout=30)

    def merge_pull(self, name, number, sha):
        self.call(f"{repo_path(name)}/pulls/{number}/merge", data={"Do": "merge"}, method="POST", timeout=30)
        return self.pull(name, number)

    def publish_status(self, name, sha, target, branch, status):
        self.call(f"{repo_path(name)}/statuses/{check_sha(sha)}", data={
            "state": status, "context": "SDLC/" + target, "description": "SDLC review and CI: " + status})
