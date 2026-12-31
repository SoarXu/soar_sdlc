"""Platform connections and project environment routing."""
from datetime import datetime, timedelta
from typing import Literal

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field, HttpUrl, SecretStr
from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, ForeignKey

from app.core.security import encrypt_integration_secret, decrypt_integration_secret
from app.services.agent_policy import Base, validate_url, Settings, model_ready


class Connection(Base):
    __tablename__ = "automation_connections"
    id = Column(Integer, primary_key=True)
    kind = Column(String(16), nullable=False)
    name = Column(String(100), nullable=False)
    url = Column(String(512), nullable=False)
    secret = Column(Text, nullable=False)
    enabled = Column(Boolean, default=True)
    concurrency = Column(Integer, default=1)
    model = Column(String(128))
    default_model = Column(Boolean, default=False)
    checked = Column(DateTime)
    error = Column(String(200))

    @property
    def online(self):
        return bool(self.enabled and not self.error and self.checked and
                    self.checked > datetime.now() - timedelta(seconds=60))

    def public(self):
        return dict(id=self.id, kind=self.kind, name=self.name, url=self.url, enabled=self.enabled,
                    model=self.model, default_model=self.default_model, concurrency=self.concurrency,
                    checked=self.checked, error=self.error, online=self.online)


class Route(Base):
    __tablename__ = "automation_routes"
    node_id = Column(Integer, primary_key=True, autoincrement=False)
    service_id = Column(Integer, ForeignKey(Connection.id))
    model_id = Column(Integer, ForeignKey(Connection.id))


class ConnectionInput(BaseModel):
    kind: Literal["service", "model"]
    name: str = Field(min_length=1, max_length=100)
    url: HttpUrl
    secret: SecretStr | None = None
    enabled: bool = True
    concurrency: int = Field(1, ge=1, le=32)
    model: str | None = Field(None, max_length=128, pattern=r"^[\w./:-]+$")
    default_model: bool = False


def save_connection(db, data, row):
    validate_url(data.url)
    url = str(data.url).rstrip("/")
    key = data.secret.get_secret_value().strip() if data.secret else ""
    if not data.name.strip() or (data.kind == "model" and not data.model):
        raise HTTPException(422, "请填写名称及模型标识")
    if row.kind != data.kind or (not key and (not row.secret or url != row.url)):
        raise HTTPException(422, "新增或更换地址时需要填写对应密钥")
    if key:
        if len(key) > 2048 or not key.isascii() or not key.isprintable():
            raise HTTPException(422, "密钥格式错误")
        try:
            row.secret = encrypt_integration_secret(key)
        except ValueError:
            raise HTTPException(503, "请配置集成加密密钥")
    if data.kind == "service" and db.query(Connection).filter_by(kind="service", url=url).filter(
            Connection.id != row.id).first():
        raise HTTPException(409, "该服务地址已存在")
    row.name, row.url, row.enabled = data.name.strip(), url, data.enabled
    row.model, row.concurrency = data.model, data.concurrency
    row.checked = row.error = None
    row.default_model = data.kind == "model" and data.enabled and data.default_model
    if row.default_model:
        db.query(Connection).filter_by(default_model=True).filter(Connection.id != row.id).update(
            {"default_model": False})
    db.add(row)
    db.commit()
    return row.public()


def call(row, path, body=None, timeout=5):
    key = decrypt_integration_secret(row.secret)
    response = httpx.request("GET" if body is None else "POST", row.url + path,
                             headers={"Authorization": "Bearer " + key}, json=body,
                             timeout=timeout, trust_env=False, follow_redirects=False)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError()
    return data


def probe(row):
    try:
        if row.kind == "service":
            data = call(row, "/api/health")
            if data.get("service") != "TestCaseAgent" or data.get("protocol") != 1:
                return "Agent 接口版本不匹配"
            if data.get("capacity", 0) < row.concurrency:
                return "最大并发超过 Agent 容量"
        else:
            data = call(row, "/models")
            if not any(isinstance(m, dict) and m.get("id") == row.model for m in data.get("data", [])):
                return "模型列表中没有该模型"
    except httpx.HTTPStatusError as exc:
        return f"连接失败，HTTP {exc.response.status_code}"
    except (httpx.HTTPError, ValueError, TypeError, InvalidToken):
        return "连接失败，请检查地址、密钥和接口格式"
    return None


def migrate(db, node_type):
    # Legacy projects keep their own model. An admin explicitly selects the trusted service.
    for row in db.query(Settings).filter(Settings.api_key.isnot(None)).with_for_update():
        if not model_ready(row):
            continue
        opts = row.options
        model = Connection(kind="model", name=f"项目 {row.project_id} · {opts['model']}"[:100],
                           url=opts["endpoint"].rstrip("/"), model=opts["model"], secret=row.api_key,
                           default_model=not db.query(Connection).filter_by(kind="model").first())
        db.add(model)
        db.flush()
        for node in db.query(node_type).filter_by(project_id=row.project_id).filter(node_type.digest.isnot(None)):
            if not db.get(Route, node.id):
                db.add(Route(node_id=node.id, model_id=model.id))
        row.api_key = None
    db.commit()
