"""Optional, separately started SDLC test automation API. No scheduler or app startup hooks."""
import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String, Text, func
from sqlalchemy.orm import declarative_base

from app.core.auth_dependencies import get_current_user, require_system_admin
from app.db.session import engine, get_db
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.project_permission_service import ensure_test_case_execute_permission
from app.services.test_case_service import create_test_case_execution
from app.services.test_run_service import _locked_mutable_test_run, update_test_run_case
from app.views.test_case_view import TestCaseExecutionCreate
from app.views.test_run_view import TestRunCaseUpdate

Base = declarative_base()
PREFIX = "/api/v1/automation"
ACTIVE = ("queued", "running")


class Node(Base):
    __tablename__ = "automation_nodes"
    id = Column(Integer, primary_key=True)
    project_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(80), nullable=False)
    target = Column(String(512), nullable=False)
    digest = Column(String(64), unique=True)
    heartbeat = Column(DateTime)


class Task(Base):
    __tablename__ = "automation_tasks"
    id = Column(Integer, primary_key=True)
    batch = Column(String(32), index=True, nullable=False)
    node_id = Column(Integer, index=True, nullable=False)
    project_id = Column(BigInteger, index=True, nullable=False)
    case_id = Column(BigInteger, index=True, nullable=False)
    run_id = Column(BigInteger, index=True)
    member_id = Column(BigInteger)
    actor_id = Column(BigInteger, nullable=False)
    title = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    snapshot = Column(String(64), nullable=False)
    mode = Column(String(10), nullable=False)
    state = Column(String(20), default="queued", index=True)
    progress = Column(Integer, default=0)
    report = Column(JSON)
    created = Column(DateTime, default=datetime.now)
    started = Column(DateTime)
    updated = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    confirmed_by = Column(BigInteger)
    decision = Column(String(12))
    confirmed_at = Column(DateTime)


@asynccontextmanager
async def lifespan(_):
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="SDLC TestCaseAgent", lifespan=lifespan)


class Register(BaseModel):
    project_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=80)
    target: HttpUrl


class Submission(BaseModel):
    node_id: int
    run_id: int | None = Field(None, gt=0)
    case_ids: list[int] = Field(min_length=1, max_length=100)
    mode: Literal["headless", "headed"] = "headless"


class Step(BaseModel):
    description: str = Field(max_length=2000)
    expected: str = Field("", max_length=2000)
    actual: str = Field("", max_length=2000)
    status: str = Field(max_length=30)


class Progress(BaseModel):
    state: Literal["running", "passed", "review", "blocked"]
    progress: int = Field(ge=0, le=100)
    steps: list[Step] = Field(default_factory=list, max_length=100)
    message: str = Field("", max_length=1000)
    request_id: str = Field("", max_length=64)


class Decision(BaseModel):
    result: Literal["passed", "failed", "blocked"]
    note: str = Field("", max_length=1000)


def check(ok, message, code=409):
    if not ok:
        raise HTTPException(code, message)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("li", "br", "p", "div", "tr"):
            self.parts.append("\n")


def plain(value):
    parser = Plain()
    parser.feed(str(value or ""))
    parser.close()
    return "".join(parser.parts).strip()


def prompt(case, target):
    steps = plain(case.steps_content)
    if not steps:
        rows = case.steps_json or []
        if isinstance(rows, dict):
            rows = rows.get("steps", [])
        steps = "\n".join(
            f"{plain(s.get('step') or s.get('description'))}\n预期结果：{plain(s.get('expected') or s.get('expected_result'))}"
            for s in rows if isinstance(s, dict) and (s.get("step") or s.get("description")))
    check(steps, f"用例 #{case.id} 缺少可执行步骤")
    content = (f"打开 {target}\n用例：{plain(case.title)}\n前置条件：{plain(case.precondition)}\n"
               f"{steps}\n预期结果：{plain(case.expected_result)}")
    check(len(content) <= 12000, f"用例 #{case.id} 超出 12000 字符")
    return content


def snapshot(db, case, member, run):
    latest = db.query(func.max(TestCaseExecutionLog.id)).filter_by(test_case_id=case.id).scalar()
    fields = [case.project_id, case.title, case.precondition, case.steps_content, case.steps_json,
              case.expected_result, latest, case.status, case.iteration_id]
    if member:
        fields.extend([member.id, member.result, member.execute_time, member.tester_id,
                       member.remark, run.iteration_id, run.id])
    return digest(json.dumps(fields, default=str, sort_keys=True, ensure_ascii=False))


def node_auth(x_agent_token: str = Header(..., min_length=32, max_length=128), db=Depends(get_db)):
    node = db.query(Node).filter_by(digest=digest(x_agent_token)).with_for_update().first()
    check(node, "节点凭证无效或已撤销", 403)
    node.heartbeat = datetime.now()
    return node


def expire(db, node_id):
    now = datetime.now()
    for state, cutoff in (("running", 90), ("queued", 86400)):
        db.query(Task).filter(Task.node_id == node_id, Task.state == state,
                              Task.updated < now - timedelta(seconds=cutoff)).update(
            {"state": "blocked", "report": {"message": "等待超时或节点失联，请核对后重试"}},
            synchronize_session=False)


@app.post(PREFIX + "/nodes")
def register(data: Register, response: Response, actor=Depends(require_system_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    ensure_test_case_execute_permission(db, data.project_id, actor)
    check(db.query(Project.id).filter_by(id=data.project_id, deleted=0).first(), "项目不可用", 404)
    url = data.target
    check(not (url.username or url.password or url.query or url.fragment) and len(str(url)) <= 512,
          "地址不能包含账号、查询参数或片段", 422)
    token = secrets.token_urlsafe(36)
    node = Node(name=data.name, target=str(url), project_id=data.project_id, digest=digest(token))
    db.add(node)
    db.commit()
    return {"id": node.id, "token": token}


@app.delete(PREFIX + "/nodes/{nid}")
def revoke(nid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    node = db.query(Node).filter_by(id=nid).with_for_update().first()
    check(node, "节点不存在", 404)
    node.digest = None
    db.query(Task).filter(Task.node_id == nid, Task.state.in_(ACTIVE)).update({"state": "cancelled"})
    db.commit()
    return {"revoked": True}


@app.post(PREFIX + "/tasks", status_code=202)
def submit(data: Submission, actor=Depends(get_current_user), db=Depends(get_db)):
    node = db.query(Node).filter_by(id=data.node_id).with_for_update().first()
    check(node and node.digest, "节点不可用")
    pid = node.project_id
    ensure_test_case_execute_permission(db, pid, actor)
    check(node.heartbeat and node.heartbeat > datetime.now() - timedelta(seconds=60), "节点离线，请检查执行器")
    check(db.query(Project.id).filter_by(id=pid, deleted=0).first(), "项目不可用", 404)
    check(len(set(data.case_ids)) == len(data.case_ids), "请勿重复选择用例")
    check(data.run_id or len(data.case_ids) == 1, "批量执行需要指定测试单")
    run = None
    members = {}
    if data.run_id:
        run = _locked_mutable_test_run(db, data.run_id)
        check(run.project_id == pid, "测试单不属于当前项目")
        members = {m.test_case_id: m for m in db.query(TestRunCase).filter_by(test_run_id=run.id)}
    batch = secrets.token_hex(16)
    expire(db, node.id)
    for cid in sorted(data.case_ids):
        case = db.query(TestCase).filter_by(id=cid, deleted=0, project_id=pid).with_for_update().first()
        member = members.get(cid)
        check(case and (not run or member), f"用例 #{cid} 不在可执行范围内")
        check(not db.query(Task.id).filter(Task.project_id == pid, Task.case_id == cid,
                  Task.run_id == data.run_id, Task.state.in_(ACTIVE)).with_for_update().first(),
              f"用例 #{cid} 已排队或执行中")
        db.add(Task(batch=batch, node_id=node.id, project_id=pid, case_id=cid, title=case.title,
                    run_id=data.run_id, member_id=member.id if member else None, actor_id=actor.id,
                    mode=data.mode, prompt=prompt(case, node.target), snapshot=snapshot(db, case, member, run)))
    db.commit()
    return {"batch": batch, "count": len(data.case_ids)}


def public(task):
    return {k: getattr(task, k) for k in ("id", "batch", "node_id", "case_id", "run_id", "title",
            "actor_id", "mode", "state", "progress", "created", "started", "updated", "confirmed_by",
            "decision", "confirmed_at")}


@app.get(PREFIX + "/projects/{pid}")
def overview(pid: int, run_id: int | None = None, case_id: int | None = None, batch: str | None = None,
             before: int | None = None, actor=Depends(get_current_user), db=Depends(get_db)):
    ensure_test_case_execute_permission(db, pid, actor)
    nodes = db.query(Node).filter_by(project_id=pid).all()
    for node in nodes:
        if node.digest:
            expire(db, node.id)
    db.commit()
    query = db.query(Task).filter_by(project_id=pid)
    if run_id:
        query = query.filter_by(run_id=run_id)
    if case_id:
        query = query.filter_by(case_id=case_id)
    if batch:
        query = query.filter_by(batch=batch)
    if before:
        query = query.filter(Task.id < before)
    return {"admin": actor.is_system_admin, "nodes": [
        {"id": n.id, "name": n.name, "target": n.target, "enabled": bool(n.digest),
         "online": bool(n.digest and n.heartbeat and n.heartbeat > datetime.now() - timedelta(seconds=60))}
        for n in nodes], "tasks": [public(t) for t in query.order_by(Task.id.desc()).limit(100)]}


def authorized(db, actor, tid):
    task = db.query(Task).filter_by(id=tid).with_for_update().first()
    check(task, "任务不存在", 404)
    ensure_test_case_execute_permission(db, task.project_id, actor)
    return task


@app.get(PREFIX + "/tasks/{tid}")
def report(tid: int, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    return {**public(task), "report": task.report, "prompt": task.prompt}


@app.post(PREFIX + "/tasks/{tid}/cancel")
def cancel(tid: int, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    check(actor.id == task.actor_id or actor.is_system_admin, "只能取消自己的任务", 403)
    check(task.state in ACTIVE, "任务已结束")
    task.state = "cancelled"
    db.commit()
    return public(task)


@app.post(PREFIX + "/claim")
def claim(node=Depends(node_auth), db=Depends(get_db)):
    expire(db, node.id)
    task = db.query(Task).filter_by(node_id=node.id, state="queued").order_by(Task.id).with_for_update().first()
    if not task or db.query(Task.id).filter_by(node_id=node.id, state="running").first():
        db.commit()
        return {}
    actor = db.query(User).filter_by(id=task.actor_id, deleted=0, is_active=True).first()
    case = db.query(TestCase).filter_by(id=task.case_id, project_id=node.project_id, deleted=0).first()
    run = db.get(TestRun, task.run_id) if task.run_id else None
    member = db.get(TestRunCase, task.member_id) if task.member_id else None
    try:
        ensure_test_case_execute_permission(db, node.project_id, actor)
        check(db.query(Project.id).filter_by(id=node.project_id, deleted=0).first(), "项目不可用")
        check(case and (not task.run_id or (run and not run.deleted and run.project_id == node.project_id
              and run.status != "finished" and member and member.test_case_id == case.id
              and member.test_run_id == run.id)) and snapshot(db, case, member, run) == task.snapshot, "任务已过期")
    except HTTPException:
        task.state = "blocked"
        task.report = {"message": "权限、测试单或用例已变化"}
        db.commit()
        return {}
    task.started = datetime.now()
    task.state = "running"
    db.commit()
    return {"id": task.id, "target": node.target, "test_case": task.prompt, "browser_mode": task.mode}


@app.post(PREFIX + "/tasks/{tid}/progress")
def progress(tid: int, data: Progress, node=Depends(node_auth), db=Depends(get_db)):
    task = db.query(Task).filter_by(id=tid, node_id=node.id).with_for_update().first()
    check(task and task.state == "running", "任务已停止或不存在")
    if task.updated < datetime.now() - timedelta(seconds=90):
        expire(db, node.id)
        db.commit()
        raise HTTPException(409, "任务已超时")
    task.state = data.state
    task.updated = datetime.now()
    task.progress = data.progress
    if data.state == "passed":
        check(data.progress == 100 and data.steps and all(s.status == "success" for s in data.steps), "缺少通过依据")
    task.report = data.model_dump()
    db.commit()
    return {"state": task.state}


@app.post(PREFIX + "/tasks/{tid}/confirm")
def confirm(tid: int, data: Decision, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    check(task.state in ("passed", "review", "blocked") and not task.confirmed_by, "结果未就绪或已确认")
    check(data.result != "passed" or task.state == "passed", "此任务没有完整通过依据")
    check(data.result != "failed" or data.note.strip(), "请填写失败原因")
    run = member = None
    if task.run_id:
        run = _locked_mutable_test_run(db, task.run_id)
        member = db.query(TestRunCase).filter_by(id=task.member_id, test_run_id=run.id,
                                                  test_case_id=task.case_id).with_for_update().first()
        check(member and run.project_id == task.project_id, "用例不在当前测试单中")
    case = db.query(TestCase).filter_by(id=task.case_id, deleted=0, project_id=task.project_id).with_for_update().first()
    check(case and snapshot(db, case, member, run) == task.snapshot, "用例或执行记录已变化，请重新执行")
    task.confirmed_by, task.confirmed_at, task.decision = actor.id, datetime.now(), data.result
    task.report = {**(task.report or {}), "note": data.note}
    # Existing services commit the decision and formal execution together. Never use review time as test time.
    actual = f"AI 任务 #{task.id} · {data.note or (task.report.get('message') or task.state)}"
    steps = [{"step": plain(case.steps_content) or plain(case.title), "expected": plain(case.expected_result),
              "actual": actual, "result": data.result}]
    when = task.started or task.created
    if run:
        update_test_run_case(db, member.id, TestRunCaseUpdate(tester_id=actor.id, execute_time=when,
                             steps_result_json=steps), actor_id=actor.id)
    else:
        create_test_case_execution(db, case.id, TestCaseExecutionCreate(executor_id=actor.id,
                                   execute_time=when, steps_result_json=steps))
    return public(task)
