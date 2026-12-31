"""Environment-scoped test identities. Only the browser login API receives passwords."""
import json
import threading
from datetime import datetime
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field, HttpUrl, SecretStr
from sqlalchemy import Column, Integer, String, Text, DateTime, UniqueConstraint

from app.core.security import encrypt_integration_secret as seal, decrypt_integration_secret as unseal
from app.services.agent_policy import Base, validate_url
from app.services.agent_catalog import call


class Account(Base):
    __tablename__ = "automation_accounts"
    __table_args__ = (UniqueConstraint("node_id", "name"),)
    id = Column(Integer, primary_key=True)
    node_id = Column(Integer, nullable=False)
    name = Column(String(80), nullable=False)
    username = Column(String(160), nullable=False)
    url = Column(String(512), nullable=False)
    secret = Column(Text, nullable=False)
    session = Column(Text)
    checked = Column(DateTime)
    error = Column(String(200))
    revision = Column(Integer, nullable=False, default=1)

    def public(self):
        return dict(id=self.id, node_id=self.node_id, name=self.name, username=self.username,
                    url=self.url, checked=self.checked, ready=bool(self.session), error=self.error)


class Credentials(BaseModel):
    node_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=160)
    password: SecretStr | None = Field(None, max_length=512)
    url: HttpUrl


class RuleAccount(Base):
    __tablename__ = "automation_rule_accounts"
    environment_id = Column(Integer, primary_key=True, autoincrement=False)
    account_id = Column(Integer, nullable=False, index=True)


def save_account(db, node, data, account):
    validate_url(data.url)
    if urlsplit(str(data.url))[:2] != urlsplit(node.target)[:2]:
        raise HTTPException(422, "登录地址与测试入口必须同协议、同主机、同端口")
    if not data.name.strip() or not data.username.strip():
        raise HTTPException(422, "请填写账号名称和用户名")
    if db.query(Account).filter_by(node_id=node.id, name=data.name.strip()).filter(Account.id != account.id).first():
        raise HTTPException(409, "该环境已存在同名账号")
    password = data.password.get_secret_value() if data.password else ""
    changed = account.url != str(data.url) or account.username != data.username.strip()
    if not password and (changed or not account.secret):
        raise HTTPException(422, "新增账号、修改用户名或登录地址时请填写密码")
    if password:
        try:
            account.secret = seal(password)
        except ValueError:
            raise HTTPException(503, "请检查集成加密密钥")
        account.session = account.checked = account.error = None
    account.revision = (account.revision or 0) + 1
    account.name, account.username, account.url = data.name.strip(), data.username.strip(), str(data.url)
    db.add(account)
    db.commit()
    return account.public()


# The automation API runs as one process. Serialize refreshes for the same account
# without holding a SQL transaction while Chromium starts.
_login_locks = [threading.Lock() for _ in range(128)]


def authenticate(db, account, target, service, mode):
    aid = account.id
    if not service or not service.enabled:
        raise HTTPException(409, "Agent 服务不可用")
    db.expunge(service)
    db.commit()
    guard = _login_locks[aid % len(_login_locks)]
    if not guard.acquire(timeout=20):
        raise HTTPException(409, "此账号正在登录，请稍后重试")
    try:
        current = db.get(Account, aid, populate_existing=True)
        if not current:
            raise HTTPException(409, "账号已删除")
        return _authenticate(db, current, target, service, mode)
    finally:
        guard.release()


def _authenticate(db, account, target, service, mode):
    if not service or not service.enabled:
        raise HTTPException(409, "Agent 服务不可用")
    aid, revision, nid = account.id, account.revision, account.node_id
    if mode == "auto" and account.error and not account.session:
        raise HTTPException(409, "上次登录失败，请管理员先测试登录")
    if urlsplit(account.url)[:2] != urlsplit(target)[:2]:
        raise HTTPException(409, "账号与测试环境不匹配")
    try:
        body = dict(url=account.url, target=target, username=account.username,
                    password=unseal(account.secret), manual=mode == "manual")
        if mode in ("auto", "test") and account.session:
            body["state"] = json.loads(unseal(account.session))
    except (InvalidToken, ValueError):
        raise HTTPException(409, "账号解密失败，请重新保存密码")
    db.commit()
    state = None
    try:
        answer = call(service, "/api/login", body, timeout=120 if body["manual"] else 50)
        error = {"origin": "登录地址或表单提交地址跨站",
                 "public": "请将测试入口设为登录后才能访问的页面",
                 "browser": "请检查浏览器、登录表单或使用人工辅助登录"}.get(
                     answer.get("error"), "登录未通过，请检查凭据或使用人工辅助登录")
        value = answer.get("state")
        if isinstance(value, dict):
            cookies, origins = value["cookies"], value["origins"]
            host = urlsplit(target)
            if (isinstance(cookies, list) and isinstance(origins, list) and (cookies or origins)
                    and all(c["domain"].lstrip(".") == host.hostname for c in cookies)
                    and all(urlsplit(o["origin"])[:2] == host[:2] for o in origins)):
                encoded = json.dumps(dict(cookies=cookies, origins=origins))
                if len(encoded) <= 40000:
                    state, error = encoded, None
                else:
                    error = "登录态超过 40 KB，请精简测试站点存储"
    except (httpx.HTTPError, ValueError, InvalidToken, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "登录服务不可用，请检查 Agent 服务或稍后重试")
    current = db.get(Account, aid, with_for_update=True, populate_existing=True)
    if not current or current.revision != revision or current.node_id != nid:
        raise HTTPException(409, "账号已变化，请重新操作")
    current.session = seal(state) if state else None
    current.error, current.checked = error, datetime.now()
    current.revision += 1
    db.commit()
    if error:
        raise HTTPException(409, error)
    return state
