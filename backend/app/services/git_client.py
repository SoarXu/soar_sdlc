"""Bounded, authenticated requests against a verified Git connection."""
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


class GitClient:
    """Common HTTP, authentication and safe branch creation for hosted Git APIs."""

    def __init__(self, connection, *, account=None, bearer=None):
        if (not connection or connection.deleted or connection.provider != self.provider
                or not connection.enabled or connection.connection_status != "connected"):
            raise HTTPException(409, f"请先启用并验证 {self.label} 连接")
        self.root = validated_root(connection.base_url)
        self.base = self.root + self.api_path
        self.username = account.username if account else connection.authenticated_username
        if account and not bearer:
            raise HTTPException(403, "请重新授权 Git 账号")
        try:
            token = bearer or decrypt_secret(connection.access_token_encrypted or "")
        except (InvalidToken, SecretConfigurationError):
            raise HTTPException(409, f"无法读取 {self.label} 凭证，请检查平台连接") from None
        self.headers = {"Authorization": "Bearer " + token} if bearer else self.token_header(token)
        self.headers["Content-Type"] = "application/json"
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def call(self, path, *, params=None, data=None, raw=False, method=None, timeout=5, accept=None):
        suffix = "?" + urlencode(params) if params else ""
        headers = {**self.headers, "Accept": accept} if accept else self.headers
        request = Request(self.base + path + suffix, headers=headers,
                          data=json.dumps(data).encode() if data is not None else None, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                limit = 1_048_576 if raw else 4_194_304
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise HTTPException(502, f"{self.label} 响应过大，请在远端查看详情")
                if raw:
                    return data.decode("utf-8", errors="replace")
                result = json.loads(data) if data else {}
                if not isinstance(result, (dict, list)):
                    raise ValueError
                return result
        except HTTPError as exc:
            exc.close()
            if exc.code == 429 or (exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0"):
                raise HTTPException(429, f"{self.label} 请求频率受限，请稍后重试") from None
            if exc.code == 404:
                raise HTTPException(404, f"{self.label} 仓库或记录不存在，或账号无权访问") from None
            if exc.code in (401, 403):
                raise HTTPException(403, f"{self.label} 认证失败或权限不足（HTTP {exc.code}），请检查令牌及仓库权限") from None
            if exc.code == 409 and path.endswith("/branches") and request.get_method() == "POST":
                raise HTTPException(409, f"{self.label} 分支已存在，请刷新列表或更换名称") from None
            if exc.code == 409 and path.endswith("/repos") and request.get_method() == "POST":
                raise HTTPException(409, "仓库已存在，请更换名称或选择导入已有仓库") from None
            if exc.code == 409:
                raise HTTPException(409, f"{self.label} 资源已存在或状态冲突，请刷新后重试") from None
            if exc.code in (400, 405, 422):
                raise HTTPException(422, f"{self.label} 拒绝了请求，请检查提交的参数") from None
            raise HTTPException(502, f"{self.label} 请求失败（HTTP {exc.code}），请检查连接和令牌权限") from None
        except (OSError, HttpIOError) as exc:
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise HTTPException(504, f"{self.label} 请求超时，请稍后核对远端结果") from None
            raise HTTPException(502, f"{self.label} 连接失败或中断，请检查网络和平台地址") from None
        except ValueError:
            raise HTTPException(502, f"{self.label} 响应格式异常") from None

    def branches(self, name, page):
        return self.call(self.branches_path(name), params=self.pagination(page, 50))

    def create_branch(self, name, *, new_branch_name, old_branch_name):
        path = self.branches_path(name)
        target = path + "/" + quote(new_branch_name, safe="")
        # A pre-existing branch must never be credited to a timed-out request.
        try:
            self.call(target)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            raise HTTPException(409, f"{self.label} 分支已存在，请刷新列表或更换名称")

        try:
            result = self.call(path, timeout=30, data=self.branch_data(new_branch_name, old_branch_name))
            if (not isinstance(result, dict) or result.get("name") != new_branch_name
                    or not isinstance(result.get("commit"), dict) or not result["commit"].get("id")):
                raise HTTPException(502, f"{self.label} 响应格式异常")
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
            raise HTTPException(exc.status_code, f"{self.label} {reason}，未能确认分支是否创建，请先刷新分支列表") from None


def platform_client(connection, **credentials):
    from app.services.gitea_client import GiteaClient
    from app.services.github_client import GitHubClient
    from app.services.gitlab_client import GitLabClient

    clients = {"gitea": GiteaClient, "gitlab": GitLabClient, "github": GitHubClient}
    if not connection or connection.provider not in clients:
        raise HTTPException(409, "请选择已验证的 Gitea、GitLab 或 GitHub 连接")
    return clients[connection.provider](connection, **credentials)
