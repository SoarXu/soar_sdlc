"""Small, bounded Jenkins Remote API client. Never follow server-supplied URLs."""

import base64
import hashlib
from http.client import HTTPException as TransportError
import json
import re
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from app.core.security import SecretConfigurationError, decrypt_integration_secret
from app.models.jenkins import JenkinsConnection


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_url(value: str) -> str:
    try:
        url = urlsplit(value)
        if (not url.hostname or url.username is not None or url.password is not None
                or url.query or url.fragment or url.port == 0 or not value.isascii()
                or any(c.isspace() or ord(c) < 32 for c in value)
                or not re.fullmatch(r"[\w./-]*", url.path)
                or "\\" in value or any(part in {".", ".."} for part in url.path.split("/"))):
            raise ValueError
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "请填写 Jenkins 的 HTTPS 根地址。本机可用 http://127.0.0.1:8081，可包含服务路径") from None
    return value.rstrip("/")


def job_path(name: str) -> str:
    parts = name.split("/")
    if len(parts) > 16 or any(
        not part.strip() or unquote(part) in {".", ".."} or "\\" in part
        or any(ord(c) < 32 for c in part) for part in parts
    ):
        raise HTTPException(422, "Jenkins Job 路径无效")
    return "".join("/job/" + quote(part, safe="") for part in parts)


def job_parameters(metadata: dict) -> set[str]:
    definitions = (metadata.get("property") or []) + (metadata.get("actions") or [])
    return {
        param.get("name") for group in definitions if isinstance(group, dict)
        for param in (group.get("parameterDefinitions") or []) if isinstance(param, dict)
        and param.get("type") in {"StringParameterDefinition", "TextParameterDefinition"}
    }


BUILD_FIELDS = (
    "number,queueId,timestamp,duration,building,result,"
    "actions[lastBuiltRevision[SHA1,branch[name]],totalCount,failCount,urlName,causes[userName]],"
    "artifacts[relativePath]"
)


class JenkinsClient:
    def __init__(self, connection: JenkinsConnection):
        self.base = normalize_url(connection.base_url)
        self.username = connection.username
        try:
            token = decrypt_integration_secret(connection.api_token_encrypted)
        except (InvalidToken, SecretConfigurationError):
            raise HTTPException(409, "Jenkins 凭证无法解密，请重新配置 API Token") from None
        basic = base64.b64encode(f"{self.username}:{token}".encode()).decode()
        self.headers = {"Authorization": "Basic " + basic, "Accept": "application/json"}
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def _request(self, path: str, *, data: dict | None = None):
        body = urlencode(data).encode() if data is not None else None
        request = Request(self.base + path, data=body, headers=self.headers)
        try:
            with self.opener.open(request, timeout=5) as res:
                if data is not None:
                    if res.status != 201:
                        raise HTTPException(502, "未收到 Jenkins 排队确认，请核对远端队列")
                    return res.headers.get("Location", "")
                raw = res.read(4_194_305)
                if len(raw) > 4_194_304:
                    raise HTTPException(502, "Jenkins 响应过大，请检查任务配置")
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError
                return payload, res.headers.get("X-Jenkins")
        except HTTPError as exc:
            exc.close()
            if exc.code in {401, 403}:
                raise HTTPException(502, "Jenkins 拒绝访问，请检查用户名、API Token 和账号权限") from None
            if exc.code == 404:
                raise HTTPException(404, "未找到 Jenkins 地址、Job 或队列项") from None
            if 300 <= exc.code < 400:
                raise HTTPException(502, "Jenkins 返回重定向，请填写最终服务地址") from None
            raise HTTPException(502, f"Jenkins 请求失败（HTTP {exc.code}）") from None
        except (OSError, TransportError):
            raise HTTPException(502, "无法连接 Jenkins 或请求超时，请核对地址和网络") from None
        except (ValueError, UnicodeError):
            raise HTTPException(502, "Jenkins 接口返回格式异常") from None

    def _json(self, path: str, tree: str = "") -> dict:
        suffix = "?" + urlencode({"tree": tree}) if tree else ""
        return self._request(path + "/api/json" + suffix)[0]

    def verify(self) -> str | None:
        identity, version = self._request("/whoAmI/api/json")
        if identity.get("authenticated") is not True or str(identity.get("name", "")).casefold() != self.username.casefold():
            raise HTTPException(502, "Jenkins 未确认当前账号身份，请检查 API Token")
        info, header = self._request("/api/json?tree=mode")
        if not (header or version or info.get("mode")):
            raise HTTPException(502, "该地址未返回有效的 Jenkins 服务信息")
        return (header or version or "")[:64] or None

    def list_jobs(self) -> list[dict]:
        result = []
        folders = [""]
        visited = set()
        while folders:
            parent = folders.pop()
            if parent in visited:
                continue
            if len(visited) >= 100:
                raise HTTPException(502, "Jenkins 文件夹过多，请缩小服务账号的可见范围")
            visited.add(parent)
            data = self._json(job_path(parent) if parent else "", "jobs[name,_class,buildable,color]")
            if not isinstance(data.get("jobs"), list):
                raise HTTPException(502, "无法读取 Jenkins Job 列表")
            for entry in data["jobs"]:
                if not isinstance(entry, dict) or not entry.get("name"):
                    continue
                name = (parent + "/" if parent else "") + str(entry["name"])
                if len(name) > 150:
                    continue
                kind = entry.get("_class") or ""
                if kind.endswith(("Folder", "MultiBranchProject", "MultiBranchPipeline", "MultibranchProject")):
                    folders.append(name)
                else:
                    result.append({"job_name": name, "buildable": entry.get("buildable", True) is not False
                                   and entry.get("color") != "disabled"})
        return sorted(result, key=lambda item: item["job_name"].casefold())

    def job(self, name: str, *, history=False) -> dict:
        fields = "fullName,buildable,property[parameterDefinitions[name,type]],actions[parameterDefinitions[name,type]]"
        if history:
            fields += ",builds[" + BUILD_FIELDS + "]{0,25}"
        job = self._json(job_path(name), fields)
        if job.get("fullName") != name:
            raise HTTPException(422, "Jenkins 返回的 Job 路径不匹配")
        if not history and job.get("buildable") is not True:
            raise HTTPException(409, "该 Jenkins Job 当前不可构建")
        return job

    def trigger(self, name: str, params: dict, *, parameterized: bool) -> int:
        path = job_path(name) + ("/buildWithParameters" if parameterized else "/build")
        location = self._request(path, data=params)
        match = re.search(r"/queue/item/(\d+)/?$", urlsplit(location).path)
        if not match:
            raise HTTPException(502, "Jenkins 已接收请求，但未返回队列编号，请核对远端队列")
        return int(match.group(1))

    def queue_item(self, queue_id: int) -> dict:
        return self._json(f"/queue/item/{queue_id}", "cancelled,executable[number]")

    def build(self, name: str, number: int) -> dict:
        return self._json(f"{job_path(name)}/{number}", BUILD_FIELDS)

    def deployment_result(self, name: str, number: int) -> dict:
        return self._json(f"{job_path(name)}/{number}", "number,queueId,result,building,actions[parameters[name,value]]")

    def artifact_digest(self, name: str, number: str, path: str) -> tuple[str, str]:
        if (not number.isdigit() or any(p in {"", ".", ".."} for p in path.split("/"))
                or "\\" in path or any(ord(c) < 32 for c in path)):
            raise HTTPException(422, "构建制品路径无效")
        url = f"{self.base}{job_path(name)}/{number}/artifact/{quote(path, safe='/')}"
        digest = hashlib.sha256()
        try:
            with self.opener.open(Request(url, headers={"Authorization": self.headers["Authorization"]}), timeout=15) as res:
                size = 0
                while chunk := res.read(262144):
                    size += len(chunk)
                    digest.update(chunk)
                if not size or (res.headers.get("Content-Length") and size != int(res.headers["Content-Length"])):
                    raise HTTPException(502, "制品为空或不完整")
        except HTTPError as exc:
            exc.close()
            raise HTTPException(502, "无法读取归档制品，请检查 Job 和制品权限") from None
        except (OSError, TransportError, ValueError):
            raise HTTPException(502, "下载归档制品失败，请重新核验") from None
        return url, digest.hexdigest()
