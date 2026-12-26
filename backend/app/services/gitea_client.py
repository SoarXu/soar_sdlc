"""Bounded, authenticated requests against a verified Gitea connection."""
import json
import re
from http.client import HTTPException as HttpIOError
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from app.core.security import SecretConfigurationError, decrypt_secret


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validated_root(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.port == 0 or parsed.query or parsed.fragment or "\\" in value
                or any(c.isspace() or ord(c) < 32 for c in value)
                or not re.fullmatch(r"[A-Za-z0-9_./-]*", parsed.path)
                or any(p in {".", ".."} for p in parsed.path.split("/"))
                or (parsed.scheme != "https" and not (parsed.scheme == "http" and
                    parsed.hostname in {"127.0.0.1", "localhost", "::1"}))):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "请使用 HTTPS 服务根地址。本机可以使用 HTTP 回环地址") from None
    return value.rstrip("/")


def check_sha(sha):
    if not isinstance(sha, str) or not re.fullmatch(r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?", sha):
        raise HTTPException(422, "提交必须使用完整的 Git SHA")
    return sha.lower()


def check_branch(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 255
            or name.startswith(("-", "/", ".")) or name.endswith(("/", ".", ".lock"))
            or any(part.startswith(".") or part.endswith(".lock") for part in name.split("/"))
            or any(s in name for s in ("..", "//", "@{", "\\"))
            or re.search(r"[\x00-\x20\x7f~^:?*\[]", name)):
        raise HTTPException(422, "分支名称无效")
    return name


def repo_path(name):
    parts = name.split("/")
    if len(parts) != 2 or any(not p or p in {".", ".."} or "\\" in p for p in parts):
        raise HTTPException(422, "Gitea 仓库路径无效")
    return "/repos/" + "/".join(quote(p, safe="") for p in parts)


class GiteaClient:
    def __init__(self, connection, *, account=None, bearer=None):
        if not connection or connection.deleted or connection.provider != "gitea" or not connection.enabled \
                or connection.connection_status != "connected":
            raise HTTPException(409, "请先启用并验证 Gitea 连接")
        self.base = validated_root(connection.base_url) + "/api/v1"
        try:
            self.username = account.username if account else connection.authenticated_username
            if account and not bearer:
                raise HTTPException(403, "请重新授权 Git 账号")
            token = bearer or decrypt_secret(connection.access_token_encrypted or "")
        except (InvalidToken, SecretConfigurationError):
            raise HTTPException(409, "无法读取 Gitea 凭证，请检查平台连接") from None
        self.headers = {"Authorization": ("Bearer " if bearer else "token ") + token, "Content-Type": "application/json"}
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def call(self, path, *, params=None, data=None, raw=False, method=None, timeout=5):
        suffix = "?" + urlencode(params) if params else ""
        request = Request(self.base + path + suffix, headers=self.headers,
                          data=json.dumps(data).encode() if data is not None else None, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                limit = 1_048_576 if raw else 4_194_304
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise HTTPException(502, "Gitea 响应过大，请在远端查看详情")
                if raw:
                    return data.decode("utf-8", errors="replace")
                result = json.loads(data) if data else {}
                if not isinstance(result, (dict, list)):
                    raise ValueError
                return result
        except HTTPError as exc:
            exc.close()
            if exc.code == 404:
                raise HTTPException(404, "Gitea 仓库或记录不存在，或账号无权访问") from None
            if exc.code in (401, 403):
                raise HTTPException(403, f"Gitea 认证失败或权限不足（HTTP {exc.code}），请检查令牌及仓库权限") from None
            if exc.code == 409 and path.endswith("/branches") and request.get_method() == "POST":
                raise HTTPException(409, "Gitea 分支已存在，请刷新列表或更换名称") from None
            if exc.code == 409 and path.endswith("/repos") and request.get_method() == "POST":
                raise HTTPException(409, "仓库已存在，请更换名称或选择导入已有仓库") from None
            if exc.code == 422:
                raise HTTPException(422, "Gitea 拒绝了请求，请检查提交的参数") from None
            raise HTTPException(502, f"Gitea 请求失败（HTTP {exc.code}），请检查连接和令牌权限") from None
        except (OSError, HttpIOError) as exc:
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise HTTPException(504, "Gitea 请求超时，请稍后核对远端结果") from None
            raise HTTPException(502, "Gitea 连接失败或中断，请检查网络和平台地址") from None
        except ValueError:
            raise HTTPException(502, "Gitea 响应格式异常") from None

    def create_branch(self, name, *, new_branch_name, old_branch_name):
        path = repo_path(name) + "/branches"
        target = path + "/" + quote(new_branch_name, safe="")
        # A pre-existing branch must never be credited to a timed-out request.
        try:
            self.call(target)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            raise HTTPException(409, "Gitea 分支已存在，请刷新列表或更换名称")

        try:
            result = self.call(path, timeout=30, data={
                "new_branch_name": new_branch_name, "old_branch_name": old_branch_name,
            })
            if (not isinstance(result, dict) or result.get("name") != new_branch_name
                    or not isinstance(result.get("commit"), dict) or not result["commit"].get("id")):
                raise HTTPException(502, "Gitea 响应格式异常")
            return result
        except HTTPException as exc:
            if exc.status_code not in (502, 504):
                raise
            # A push can finish after the connection closes. Never replay the POST.
            try:
                branch = self.call(target)
                base = self.call(path + "/" + quote(old_branch_name, safe=""))
                if (branch["name"] == new_branch_name and base["name"] == old_branch_name
                        and check_sha(branch["commit"]["id"]) == check_sha(base["commit"]["id"])):
                    return branch
            except (HTTPException, KeyError, TypeError):
                pass
            reason = "请求超时" if exc.status_code == 504 else "响应异常"
            raise HTTPException(exc.status_code, f"Gitea {reason}，未能确认分支是否创建，请先刷新分支列表") from None

    def create_repository(self, options):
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
