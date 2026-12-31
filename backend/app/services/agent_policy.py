"""Optional automation policies. No changes to the SDLC schema or existing release evidence."""
import json
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr, HttpUrl
from sqlalchemy import BigInteger, Column, Integer, JSON, Text, String, inspect
from sqlalchemy.orm import declarative_base

from app.core.security import encrypt_integration_secret, decrypt_integration_secret

Base = declarative_base()


class Settings(Base):
    __tablename__ = "automation_settings"
    project_id = Column(BigInteger, primary_key=True, autoincrement=False)
    options = Column(JSON, nullable=False)
    api_key = Column(Text)
    login = Column(Text)
    revision = Column(Integer, nullable=False)


class Rule(Base):
    __tablename__ = "automation_rules"
    environment_id = Column(BigInteger, primary_key=True, autoincrement=False)
    project_id = Column(BigInteger, index=True)
    node_id = Column(Integer, index=True)
    run_id = Column(BigInteger)
    actor_id = Column(BigInteger)
    gate = Column(Integer)
    first_id = Column(BigInteger)
    last_id = Column(BigInteger)
    batch = Column(String(32))
    error = Column(String(250))
    cases = Column(JSON)


class Config(BaseModel):
    revision: int = 0
    target: HttpUrl | None = None
    account: str = Field("", max_length=80)
    login: SecretStr | None = None
    clear_login: bool = False
    variables: dict[str, str] = Field(default_factory=dict, max_length=50)
    retries: int = Field(0, ge=0, le=3)
    auto_bug: bool = False


def validate_url(value):
    if value.username or value.password or value.query or value.fragment or len(str(value)) > 512:
        raise HTTPException(422, "地址不能带凭据、参数或片段")


def save_settings(db, pid, data):
    if len(json.dumps(data.variables)) > 10000 or any(not k.isidentifier() for k in data.variables):
        raise HTTPException(422, "测试变量名请用字母、数字或下划线，数据总量不能超过 10 KB")
    row = db.query(Settings).filter_by(project_id=pid).with_for_update().first()
    if not row:
        row = Settings(project_id=pid, options={}, revision=0)
        db.add(row)
    if row.revision != data.revision:
        raise HTTPException(409, "配置已更新，请重新加载")
    opts = data.model_dump(mode="json", exclude={"api_key", "login", "clear_login", "clear_key"})
    login = data.login.get_secret_value().strip() if data.login else ""
    if data.clear_login:
        row.login = None
    if row.login and row.options.get("target") != opts["target"] and not login:
        raise HTTPException(422, "更换测试地址必须重新导入或清除登录态")
    if len(login.encode()) > 40000:
        raise HTTPException(422, "登录态过长")
    if login:
        try:
            state = json.loads(login)
            host = urlsplit(str(data.target)).hostname
            if not host or not isinstance(state.get("cookies"), list) or not isinstance(state.get("origins"), list):
                raise ValueError
            if any(c["domain"].lstrip(".") != host for c in state["cookies"]) or any(
                urlsplit(o["origin"])[:2] != urlsplit(str(data.target))[:2] for o in state["origins"]
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HTTPException(422, "请导入仅属于当前测试站点的 Playwright storageState JSON")
    try:
        if login:
            row.login = encrypt_integration_secret(login)
    except ValueError:
        raise HTTPException(503, "请先配置服务端集成加密密钥")
    row.revision += 1
    row.options = {**opts, "revision": row.revision}
    db.commit()


def model_ready(row):
    # Previously disabled keys must not be activated without an explicit save.
    return bool(row and row.api_key and row.options.get("managed", True)
                and row.options.get("endpoint") and row.options.get("model"))


def runtime(row, target, model):
    opts = row.options if row else {}
    result = dict(capture=True, diagnose=True,
                  endpoint=model.url, model=model.model, api_key=decrypt_integration_secret(model.secret))
    if row and row.login and opts.get("target") == target:
        result["login"] = decrypt_integration_secret(row.login)
    return result


def release_gate(db, deployment, run_id):
    if not inspect(db.connection()).has_table(Rule.__tablename__):
        return
    rule = db.get(Rule, deployment.environment_id)
    if not rule or not rule.gate or deployment.id < rule.first_id:
        return
    from app.services.agent_tasks import Task
    if rule.last_id != deployment.id or not rule.batch or rule.run_id != run_id:
        raise HTTPException(409, "本次部署尚未完成匹配测试单的 Agent 回归")
    tasks = db.query(Task).filter_by(batch=rule.batch, project_id=rule.project_id, run_id=run_id).all()
    if not tasks or sorted(t.case_id for t in tasks) != sorted(rule.cases) or any(
        t.decision != "passed" or t.state != "passed" for t in tasks
    ):
        raise HTTPException(409, "Agent 回归尚未全部通过并人工确认，请检查测试单报告")
