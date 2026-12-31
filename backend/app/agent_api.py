"""SDLC automation API and outbound TestCaseAgent dispatcher."""
import base64
import logging
import re
import threading
import httpx
from cryptography.fernet import InvalidToken
from app.db.session import SessionLocal
from app.services.agent_accounts import Account, Credentials, RuleAccount, authenticate, save_account
from app.services.agent_catalog import Connection, ConnectionInput, Route, call, migrate, probe, save_connection
import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, HttpUrl, PositiveInt
from sqlalchemy import func
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from app.services.agent_policy import Base, Settings, Rule, Config, save_settings, runtime, validate_url
from app.services.agent_tasks import ACTIVE, Node, Task
from app.services.agent_batches import batch_page, batch_detail, case_preferences
from app.models.delivery import DeliveryEnvironment, Deployment, DeliveryRelease
from app.services.test_case_service import create_bug_from_test_case
from app.views.test_case_view import BugFromTestCaseRequest

from app.core.auth_dependencies import get_current_user, require_system_admin
from app.db.session import engine, get_db
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.project_permission_service import ensure_test_case_execute_permission, executable_test_project_ids
from app.services.test_case_service import create_test_case_execution
from app.services.test_run_service import _locked_mutable_test_run, update_test_run_case
from app.views.test_case_view import TestCaseExecutionCreate
from app.views.test_run_view import TestRunCaseUpdate

PREFIX = "/api/v1/automation"


@asynccontextmanager
async def lifespan(_):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        migrate(db, Node)
    stop = threading.Event()
    thread = threading.Thread(target=dispatch, args=(stop,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=6)


app = FastAPI(title="SDLC TestCaseAgent", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # Never echo request bodies containing API keys or login states.
    return JSONResponse(status_code=422, content={"detail": "请检查参数：" + "、".join(
        str(e["loc"][-1]) for e in exc.errors() if e["loc"])})


class Register(BaseModel):
    service_id: int
    model_id: int
    project_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=80)
    target: HttpUrl


class CaseRoute(BaseModel):
    case_id: int = Field(gt=0)
    node_id: int = Field(gt=0)
    account_id: int | None = Field(None, gt=0)


class CaseSelection(BaseModel):
    case_ids: list[PositiveInt] = Field(min_length=1, max_length=100)


class Submission(CaseSelection):
    account_id: int | None = Field(None, gt=0)
    node_id: int | None = Field(None, gt=0)
    routes: list[CaseRoute] = Field(default_factory=list, max_length=100)
    remember: bool = True
    run_id: int | None = Field(None, gt=0)
    mode: Literal["headless", "headed"] = "headless"


class Step(BaseModel):
    description: str = Field(max_length=2000)
    expected: str = Field("", max_length=2000)
    actual: str = Field("", max_length=2000)
    status: str = Field(max_length=30)


class Progress(BaseModel):
    attempt: int = Field(0, ge=0, le=3)
    cached_plan: bool = False
    no_retry: bool = False
    diagnosis: str = Field("", max_length=2000)
    image: str = Field("", max_length=1400000, pattern=r"^[a-zA-Z0-9+/=]*$")
    state: Literal["running", "passed", "review", "blocked"]
    progress: int = Field(ge=0, le=100)
    steps: list[Step] = Field(default_factory=list, max_length=100)
    message: str = Field("", max_length=1000)
    request_id: str = Field("", max_length=64)


class Decision(BaseModel):
    result: Literal["passed", "failed", "blocked"]
    note: str = Field("", max_length=1000)
    manual_override: bool = Field(False, strict=True)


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


def case_spec(case, variables=None):
    """Build the executable payload and the report from the same project data."""
    def render(value):
        def resolve_variable(match):
            key = match[1]
            check(key in (variables or {}), f"用例 #{case.id} 缺少测试变量 {key}")
            return variables[key]
        return re.sub(r"\{\{([^\W\d]\w*)\}\}", resolve_variable, plain(value)).strip()

    content = render(case.steps_content)
    steps = []
    if not content:
        rows = case.steps_json or []
        if isinstance(rows, dict):
            rows = rows.get("steps") or []
        check(isinstance(rows, list), f"用例 #{case.id} 的步骤格式无效")
        for row in rows:
            if isinstance(row, dict) and (description := render(row.get("step") or row.get("description"))):
                steps.append(dict(description=description, expected=render(row.get("expected") or row.get("expected_result"))))
    check(content or steps, f"用例 #{case.id} 缺少可执行步骤")
    return dict(version=1, title=render(case.title), precondition=render(case.precondition),
                steps_content=content, steps=steps, expected_result=render(case.expected_result))


def prompt(case, target, variables=None):
    spec = case_spec(case, variables)
    steps = spec["steps_content"] or "\n".join(
        f"{s['description']}\n预期结果：{s['expected']}" for s in spec["steps"])
    content = (f"打开 {target}\n用例：{spec['title']}\n前置条件：{spec['precondition'] or '无'}\n用例步骤：\n"
               f"{steps}\n预期结果：{spec['expected_result']}")
    check(len(content) <= 12000, f"用例 #{case.id} 超出 12000 字符")
    return content


def snapshot(db, case, member, run, latest_by_case=None):
    latest = (latest_by_case.get(case.id) if latest_by_case is not None else
              db.query(func.max(TestCaseExecutionLog.id)).filter_by(test_case_id=case.id).scalar())
    fields = [case.project_id, case.title, case.precondition, case.steps_content, case.steps_json,
              case.expected_result, latest, case.status, case.iteration_id]
    if member:
        fields.extend([member.id, member.result, member.execute_time, member.tester_id,
                       member.remark, run.iteration_id, run.id])
    return digest(json.dumps(fields, default=str, sort_keys=True, ensure_ascii=False))


@app.get(PREFIX + "/connections")
def connections(actor=Depends(require_system_admin), db=Depends(get_db)):
    return [row.public() for row in db.query(Connection).order_by(Connection.id)]


@app.post(PREFIX + "/connections")
def create_connection(data: ConnectionInput, actor=Depends(require_system_admin), db=Depends(get_db)):
    return save_connection(db, data, Connection(kind=data.kind))


def connection(db, cid):
    row = db.get(Connection, cid)
    check(row, "配置不存在", 404)
    return row


def references(db, cid):
    return db.query(Route.node_id).filter((Route.service_id == cid) | (Route.model_id == cid))


@app.put(PREFIX + "/connections/{cid}")
def update_connection(cid: int, data: ConnectionInput, actor=Depends(require_system_admin), db=Depends(get_db)):
    row = db.get(Connection, cid, with_for_update=True)
    check(row, "配置不存在", 404)
    check(not db.query(Task.id).filter(Task.node_id.in_(references(db, cid)), Task.state.in_(ACTIVE)).first(),
          "请先结束使用该配置的任务")
    return save_connection(db, data, row)


@app.delete(PREFIX + "/connections/{cid}")
def delete_connection(cid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    row = connection(db, cid)
    check(not references(db, cid).first(), "请先更换引用此配置的测试环境")
    db.delete(row)
    db.commit()
    return {"deleted": True}


def test_connection(db, row):
    url, secret = row.url, row.secret
    db.expunge(row)
    db.commit()
    error = probe(row)
    current = db.get(Connection, row.id, with_for_update=True)
    check(current and current.url == url and current.secret == secret, "配置已变化")
    current.checked, current.error = datetime.now(), error
    db.commit()
    return current.public()


@app.post(PREFIX + "/connections/{cid}/test")
def test_saved(cid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    return test_connection(db, connection(db, cid))


def resolve(db, nid):
    route = db.get(Route, nid)
    service = db.get(Connection, route.service_id) if route and route.service_id else None
    model = db.get(Connection, route.model_id) if route and route.model_id else None
    return service, model


def _environment_info(node, service, model):
    return dict(id=node.id, name=node.name, target=node.target, enabled=bool(node.digest),
                service_id=service and service.id, service=service and service.name,
                service_url=service and service.url, model_id=model and model.id, model=model and model.name,
                online=bool(node.digest and service and service.online and model and model.enabled))


def environment_view(db, node):
    return _environment_info(node, *resolve(db, node.id))


def environment_views(db, nodes):
    routes = {r.node_id: r for r in db.query(Route).filter(Route.node_id.in_([n.id for n in nodes]))}
    ids = {cid for r in routes.values() for cid in (r.service_id, r.model_id) if cid}
    connections = {c.id: c for c in db.query(Connection).filter(Connection.id.in_(ids))}
    for node in nodes:
        route = routes.get(node.id)
        yield _environment_info(node, connections.get(route.service_id) if route else None,
                                connections.get(route.model_id) if route else None)


@app.get(PREFIX + "/projects/{pid}/environments")
def list_environments(pid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    project_check(db, pid)
    return [environment_view(db, node) for node in db.query(Node).filter_by(
        project_id=pid).filter(Node.digest.isnot(None))]


def account_node(db, pid, nid):
    node = db.get(Node, nid, with_for_update=True)
    check(node and node.digest and node.project_id == pid, "测试环境不存在", 404)
    return node


def selected_account(db, nid, aid):
    row = db.query(Account).filter_by(id=aid, node_id=nid).first()
    check(row, "账号不属于当前测试环境", 409)
    return row


def account_editable(db, row):
    check(not db.query(RuleAccount).filter_by(account_id=row.id).first(), "请先停用引用此账号的部署回归策略")
    check(not any((r.report or {}).get("account_id") == row.id for r in db.query(Task.report).filter(
        Task.node_id == row.node_id, Task.state.in_(ACTIVE))), "请先结束使用此账号的任务")


@app.post(PREFIX + "/settings/{pid}/accounts")
def create_account(pid: int, data: Credentials, actor=Depends(require_system_admin), db=Depends(get_db)):
    node = account_node(db, pid, data.node_id)
    return save_account(db, node, data, Account(node_id=node.id))


@app.put(PREFIX + "/settings/{pid}/accounts/{aid}")
def edit_account(pid: int, aid: int, data: Credentials, actor=Depends(require_system_admin), db=Depends(get_db)):
    node = account_node(db, pid, data.node_id)
    row = selected_account(db, node.id, aid)
    account_editable(db, row)
    return save_account(db, node, data, row)


@app.delete(PREFIX + "/settings/{pid}/accounts/{aid}")
def remove_account(pid: int, aid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    row = db.get(Account, aid)
    check(row, "账号不存在", 404)
    account_node(db, pid, row.node_id)
    account_editable(db, row)
    db.delete(row)
    db.commit()
    return {"deleted": True}


@app.post(PREFIX + "/settings/{pid}/accounts/{aid}/{mode}")
def verify_account(pid: int, aid: int, mode: Literal["test", "renew", "manual"],
                   actor=Depends(require_system_admin), db=Depends(get_db)):
    row = db.get(Account, aid)
    check(row, "账号不存在", 404)
    node = account_node(db, pid, row.node_id)
    service, _ = resolve(db, node.id)
    authenticate(db, row, node.target, service, mode)
    return row.public()


def expire(db, node_id):
    now = datetime.now()
    for state, cutoff in (("running", 90), ("queued", 86400)):
        expired = db.query(Task).filter(Task.node_id == node_id, Task.state == state,
                                        Task.updated < now - timedelta(seconds=cutoff)).with_for_update().all()
        for task in expired:
            task.state = "blocked"
            task.report = {**(task.report or {}), "message": "等待超时或测试环境失联，请核对后重试"}
        if expired:
            db.flush()


@app.post(PREFIX + "/nodes")
def register(data: Register, actor=Depends(require_system_admin), db=Depends(get_db)):
    return save_environment(db, actor, data, None)


@app.put(PREFIX + "/nodes/{nid}")
def edit_environment(nid: int, data: Register, actor=Depends(require_system_admin), db=Depends(get_db)):
    return save_environment(db, actor, data, nid)


def save_environment(db, actor, data, nid):
    ensure_test_case_execute_permission(db, data.project_id, actor)
    project_check(db, data.project_id)
    validate_url(data.target)
    check(data.name.strip(), "请填写环境名称", 422)
    for cid, kind in ((data.service_id, "service"), (data.model_id, "model")):
        row = db.get(Connection, cid, with_for_update=True)
        check(row and row.enabled and row.kind == kind, "服务或模型不可用")
    if nid:
        node = db.get(Node, nid, with_for_update=True)
        check(node and node.digest and node.project_id == data.project_id, "测试环境不可用")
        check(not db.query(Task.id).filter(Task.node_id == nid, Task.state.in_(ACTIVE)).first(), "请先结束当前任务")
        check(not db.query(Rule).filter_by(node_id=nid).first(), "请先停用部署回归策略")
        if node.target != str(data.target) or db.get(Route, nid).service_id != data.service_id:
            check(not db.query(Account.id).filter_by(node_id=nid).first(), "更换入口或服务前请先移除关联账号")
    else:
        node = Node(project_id=data.project_id, digest=secrets.token_hex(32))
        db.add(node)
    node.name, node.target = data.name.strip(), str(data.target)
    db.flush()
    db.merge(Route(node_id=node.id, service_id=data.service_id, model_id=data.model_id))
    db.commit()
    return {"id": node.id}


@app.delete(PREFIX + "/nodes/{nid}")
def revoke(nid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    node = db.query(Node).filter_by(id=nid).with_for_update().first()
    check(node, "测试环境不存在", 404)
    check(not db.query(Rule).filter_by(node_id=nid).first(), "请先停用该测试环境的部署回归策略")
    check(not db.query(Task.id).filter(Task.node_id == nid, Task.state.in_(ACTIVE)).first(), "请先结束当前任务")
    check(not db.query(Account.id).filter_by(node_id=nid).first(), "请先移除关联账号")
    node.digest = None
    db.query(Route).filter_by(node_id=nid).delete()
    db.commit()
    return {"revoked": True}


@app.post(PREFIX + "/case-options")
def case_options(data: CaseSelection, actor=Depends(get_current_user), db=Depends(get_db)):
    """Resolve a library selection from the actual cases, without trusting client project IDs."""
    check(len(set(data.case_ids)) == len(data.case_ids), "请勿重复选择用例")
    cases = db.query(TestCase.id, TestCase.project_id, Project.name).join(
        Project, Project.id == TestCase.project_id).filter(
        TestCase.id.in_(data.case_ids), TestCase.deleted == 0,
        TestCase.project_id.in_(executable_test_project_ids(db, actor))).order_by(TestCase.id).all()
    check(len(cases) == len(data.case_ids), "部分用例不可用或没有执行权限，请刷新后重新选择", 403)
    projects = {}
    for cid, pid, name in cases:
        project = projects.setdefault(pid, dict(id=pid, name=name, case_ids=[], nodes=[], accounts=[],
                                                preferences=[], login_target=None))
        project["case_ids"].append(cid)
    pids = list(projects)
    for pid, options in db.query(Settings.project_id, Settings.options).filter(
            Settings.project_id.in_(pids), Settings.login.isnot(None)):
        projects[pid]["login_target"] = options.get("target")
    nodes = {n.id: n for n in db.query(Node).filter(
        Node.project_id.in_(pids), Node.digest.isnot(None)).order_by(Node.id)}
    for view in environment_views(db, nodes.values()):
        projects[nodes[view["id"]].project_id]["nodes"].append(view)
    for row in db.query(Account.id, Account.name, Account.node_id).filter(Account.node_id.in_(list(nodes))):
        projects[nodes[row.node_id].project_id]["accounts"].append(dict(row._mapping))
    for pref in case_preferences(db, pids, actor.id, case_ids=data.case_ids):
        projects[pref.pop("project_id")]["preferences"].append(pref)
    return {"projects": list(projects.values()), "admin": actor.is_system_admin}


@app.post(PREFIX + "/tasks", status_code=202)
def submit(data: Submission, actor=Depends(get_current_user), db=Depends(get_db)):
    return enqueue_tasks(data, actor, db)


def submission_routes(data, actor, db):
    check(len(set(data.case_ids)) == len(data.case_ids), "请勿重复选择用例")
    if data.routes:
        check(not data.node_id and not data.account_id, "请勿混用统一配置和逐条配置")
        routes = {r.case_id: r for r in data.routes}
        check(len(routes) == len(data.routes) and set(routes) == set(data.case_ids), "请为每条已选用例指定唯一的测试环境")
    else:
        check(data.node_id, "请选择测试环境")
        routes = {cid: CaseRoute(case_id=cid, node_id=data.node_id, account_id=data.account_id)
                  for cid in data.case_ids}
    # Lock each environment once, in a consistent order even for overlapping batches.
    nids = {r.node_id for r in routes.values()}
    nodes = {n.id: n for n in db.query(Node).filter(Node.id.in_(nids), Node.digest.isnot(None))
             .order_by(Node.id).with_for_update()}
    check(len(nodes) == len(nids), "测试环境不可用，请重新选择")
    pids = {n.project_id for n in nodes.values()}
    check(not data.run_id or len(pids) == 1, "测试单的环境必须属于同一个项目")
    allowed = executable_test_project_ids(db, actor).filter(Project.id.in_(pids))
    check(allowed.count() == len(pids), "部分项目不可用或没有测试执行权限", 403)
    aids = {r.account_id for r in routes.values() if r.account_id}
    accounts = {a.id: a for a in db.query(Account.id, Account.node_id, Account.name)
                .filter(Account.id.in_(aids), Account.node_id.in_(nids))} if aids else {}
    for cid, route in routes.items():
        account = accounts.get(route.account_id)
        check(not route.account_id or (account and account.node_id == route.node_id),
              f"用例 #{cid} 的账号不属于所选测试环境，请重新选择")
    for view in environment_views(db, nodes.values()):
        check(view["online"], f"测试环境「{view['name']}」不可用，请检查 Agent 服务连接和模型配置")
        expire(db, view["id"])
    return pids, routes, nodes, accounts


def enqueue_tasks(data, actor, db, rule=None, deployment=None):
    pids, routes, nodes, accounts = submission_routes(data, actor, db)
    run = None
    members = {}
    if data.run_id:
        run = _locked_mutable_test_run(db, data.run_id)
        check(run.project_id in pids, "测试单不属于当前项目")
        members = {m.test_case_id: m for m in db.query(TestRunCase).filter(
            TestRunCase.test_run_id == run.id, TestRunCase.test_case_id.in_(data.case_ids))}
    batch = secrets.token_hex(16)
    configs = dict(db.query(Settings.project_id, Settings.options).filter(Settings.project_id.in_(pids)).all())
    library = not run and len(data.case_ids) > 1
    if rule:
        rule.last_id, rule.batch, rule.cases, rule.error = deployment.id, batch, data.case_ids, None
    cases = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_(data.case_ids),
             TestCase.deleted == 0, TestCase.project_id.in_(pids)).order_by(TestCase.id).with_for_update()}
    active = db.query(Task.case_id).filter(Task.project_id.in_(pids), Task.case_id.in_(data.case_ids),
              Task.run_id == data.run_id, Task.state.in_(ACTIVE)).with_for_update().first()
    if active:
        raise HTTPException(409, f"用例 #{active.case_id} 已排队或执行中")
    latest = dict(db.query(TestCaseExecutionLog.test_case_id, func.max(TestCaseExecutionLog.id))
                  .filter(TestCaseExecutionLog.test_case_id.in_(data.case_ids))
                  .group_by(TestCaseExecutionLog.test_case_id).all())
    for cid in sorted(data.case_ids):
        case = cases.get(cid)
        member = members.get(cid)
        check(case and (not run or member), f"用例 #{cid} 不在可执行范围内")
        route = routes[cid]
        node, account = nodes[route.node_id], accounts.get(route.account_id)
        check(case.project_id == node.project_id, f"用例 #{cid} 的测试环境不属于该用例项目")
        opts = configs.get(case.project_id, {})
        content = prompt(case, node.target, opts.get("variables"))
        meta = dict(account_id=route.account_id, account_name=account.name if account else None, library=int(library),
                    node_name=node.name, run_name=run.name if run else None, remember=int(data.remember and not rule),
                    revision=opts.get("revision", 0), retries=opts.get("retries", 0),
                    auto_bug=opts.get("auto_bug", False), attempt=0,
                    deployment=deployment.id if deployment else None)
        db.add(Task(batch=batch, node_id=node.id, project_id=case.project_id, case_id=cid, title=case.title, report=meta,
                    run_id=data.run_id, member_id=member.id if member else None, actor_id=actor.id,
                    mode=data.mode, prompt=content, snapshot=snapshot(db, case, member, run, latest)))
    if not rule:
        db.commit()
    return {"batch": batch, "count": len(data.case_ids)}


def public(task):
    meta = task.report or {}
    return {"account_id": meta.get("account_id"), "account_name": meta.get("account_name"),
            "attempt": meta.get("attempt", 0), "deployment": meta.get("deployment"),
            **{k: getattr(task, k) for k in ("id", "batch", "node_id", "case_id", "run_id", "title",
            "actor_id", "mode", "state", "progress", "created", "started", "updated", "confirmed_by",
            "decision", "confirmed_at")}}


@app.get(PREFIX + "/batches")
def batches(project_id: int | None = None, run_id: int | None = None, case_id: int | None = None,
            status: Literal["queued", "running", "finished", "cancelled", "pending", "issues"] | None = None,
            source: Literal["case", "library", "run", "deployment"] | None = None, keyword: str = Query("", max_length=120),
            page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=50),
            actor=Depends(get_current_user), db=Depends(get_db)):
    return batch_page(db, actor, project_id, run_id, case_id, status, source, keyword.strip(), page, page_size)


@app.get(PREFIX + "/batches/{batch}")
def batch(batch: str, actor=Depends(get_current_user), db=Depends(get_db)):
    return batch_detail(db, actor, batch)


@app.get(PREFIX + "/projects/{pid}")
def overview(pid: int, run_id: int | None = None, case_id: int | None = None, batch: str | None = None,
             before: int | None = None, include_tasks: bool = True,
             actor=Depends(get_current_user), db=Depends(get_db)):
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
    config = db.get(Settings, pid)
    return {"has_login": bool(config and config.login),
            "login_target": config.options.get("target") if config and config.login else None,
            "preferences": case_preferences(db, [pid], actor.id, case_id=case_id, run_id=run_id),
            "accounts": [dict(id=a.id, name=a.name, node_id=a.node_id) for a in db.query(Account).join(
                Node, Node.id == Account.node_id).filter(Node.project_id == pid, Node.digest.isnot(None))],
            "admin": actor.is_system_admin, "nodes": list(environment_views(db, nodes)),
            "tasks": [public(t) for t in query.order_by(Task.id.desc()).limit(100)] if include_tasks else []}


def authorized(db, actor, tid):
    task = db.query(Task).filter_by(id=tid).with_for_update().first()
    check(task, "任务不存在", 404)
    ensure_test_case_execute_permission(db, task.project_id, actor)
    return task


@app.get(PREFIX + "/tasks/{tid}")
def report(tid: int, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    return {**public(task), "report": task.report, "prompt": task.prompt}


@app.get(PREFIX + "/executions/{execution_id}/screenshot", response_class=Response)
def execution_screenshot(execution_id: int, actor=Depends(get_current_user), db=Depends(get_db)):
    missing = "没有对应的 AI 执行记录"
    log = db.get(TestCaseExecutionLog, execution_id)
    check(log, missing, 404)
    pid = db.query(TestCase.project_id).filter_by(id=log.test_case_id, deleted=0).scalar()
    check(pid, missing, 404)
    ensure_test_case_execute_permission(db, pid, actor)

    steps = log.steps_result_json
    check(isinstance(steps, list) and len(steps) == 1 and isinstance(steps[0], dict), missing, 404)
    step = steps[0]
    check(step.get("result") == log.result and "actual_html" not in step, missing, 404)
    if "agent_task_id" in step:
        tid = step["agent_task_id"]
        check(type(tid) is int and 0 < tid <= 2147483647, missing, 404)
    else:
        # Legacy confirmations only have the task number in the plain-text summary.
        marker = re.match(r"^AI 任务 #([1-9][0-9]{0,9}) · ", str(step.get("actual", "")))
        check(marker, missing, 404)
        tid = int(marker[1])

    # A task number alone is not proof. Match the original confirmation and only
    # read its final frame, never a retry screenshot, prompt or full report.
    row = db.query(Task.report["image"].as_string()).filter(
        Task.id == tid, Task.project_id == pid, Task.case_id == log.test_case_id,
        Task.run_id == log.test_run_id, Task.member_id == log.test_run_case_id,
        Task.confirmed_by.isnot(None), Task.confirmed_by == log.executor_id, Task.decision == log.result,
        func.coalesce(Task.started, Task.created) == log.execute_time,
    ).first()
    check(row, missing, 404)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    try:
        image = base64.b64decode(row[0] or "", validate=True)
    except (TypeError, ValueError):
        image = b""
    if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
        return Response(status_code=204, headers=headers)
    return Response(content=image, media_type="image/jpeg", headers=headers)


@app.post(PREFIX + "/tasks/{tid}/cancel")
def cancel(tid: int, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    check(actor.id == task.actor_id or actor.is_system_admin, "只能取消自己的任务", 403)
    check(task.state in ACTIVE, "任务已结束")
    cancel_remote(db, task)
    task.state = "cancelled"
    db.commit()
    return public(task)


def claim(db, node):
    config = db.get(Settings, node.project_id)
    service, model = resolve(db, node.id)
    if not service or not service.online or not model or not model.enabled:
        return {}
    service = db.get(Connection, service.id, with_for_update=True)
    # Use a current locking read even under MySQL REPEATABLE READ.
    active = db.query(Task.id).join(Route, Route.node_id == Task.node_id).filter(
        Route.service_id == service.id, Task.state == "running").with_for_update().all()
    if len(active) >= service.concurrency:
        return {}
    task = db.query(Task).filter_by(node_id=node.id, state="queued").order_by(Task.id).with_for_update().first()
    if not task:
        return {}
    actor = db.query(User).filter_by(id=task.actor_id, deleted=0, is_active=True).first()
    case = db.query(TestCase).filter_by(id=task.case_id, project_id=node.project_id, deleted=0).first()
    run = db.get(TestRun, task.run_id) if task.run_id else None
    member = db.get(TestRunCase, task.member_id) if task.member_id else None
    try:
        meta = task.report or {}
        context = runtime(config, node.target, model)
        check(meta.get("revision", 0) == (config.revision if config else 0), "配置已变化")
        verify_deployment(db, task)
        check(actor, "执行人不可用")
        ensure_test_case_execute_permission(db, node.project_id, actor)
        check(db.query(Project.id).filter_by(id=node.project_id, deleted=0).first(), "项目不可用")
        check(case and (not task.run_id or (run and not run.deleted and run.project_id == node.project_id
              and run.status != "finished" and member and member.test_case_id == case.id
              and member.test_run_id == run.id)) and snapshot(db, case, member, run) == task.snapshot, "任务已过期")
        spec = case_spec(case, config.options.get("variables") if config else None)
    except (HTTPException, ValueError, InvalidToken):
        task.state = "blocked"
        task.report = {**meta, "message": "权限、配置、部署或用例已变化，请重新执行"}
        db.commit()
        return {}
    task.report = {**meta, "remote_id": secrets.token_hex(16)}
    task.started = datetime.now()
    task.state = "running"
    scope = digest(json.dumps([node.project_id, node.id, node.target, task.case_id, meta.get("account_id"),
                               service.id, model.id, task.mode, meta.get("revision")]))
    payload = dict(id=task.id, plan_scope=scope, request_id=task.report["remote_id"], target=node.target,
                   test_case=task.prompt, case_spec=spec, browser_mode=task.mode, runtime=context, attempt=meta.get("attempt", 0))
    db.commit()
    return payload


def progress(tid, data, node, db):
    task = db.query(Task).filter_by(id=tid, node_id=node.id).with_for_update().first()
    check(task and task.state == "running", "任务已停止或不存在")
    if task.updated < datetime.now() - timedelta(seconds=90):
        expire(db, node.id)
        db.commit()
        raise HTTPException(409, "任务已超时")
    meta = task.report or {}
    check(data.attempt == meta.get("attempt", 0), "任务已重试")
    verify_deployment(db, task)
    task.state = data.state
    task.updated = datetime.now()
    task.progress = data.progress
    if data.state == "passed":
        check(data.progress == 100 and data.steps and all(s.status == "success" for s in data.steps), "缺少通过依据")
    task.report = {**meta, **data.model_dump()}
    if not data.no_retry and data.state in ("review", "blocked") and data.attempt < meta.get("retries", 0):
        history = meta.get("history", []) + [dict(state=data.state, message=data.message,
                                                 diagnosis=data.diagnosis, image=data.image)]
        task.report = {**task.report, "history": history, "attempt": data.attempt + 1, "image": "", "steps": [],
                       "message": "", "diagnosis": "", "cached_plan": False}
        task.state, task.progress, task.started = "queued", 0, None
    db.commit()
    return {"state": task.state}


@app.post(PREFIX + "/tasks/{tid}/confirm")
def confirm(tid: int, data: Decision, actor=Depends(get_current_user), db=Depends(get_db)):
    task = authorized(db, actor, tid)
    verify_deployment(db, task)
    check(task.state in ("passed", "review", "blocked") and not task.confirmed_by, "结果未就绪或已确认")
    override = data.result == "passed" and task.state in ("review", "blocked")
    check(data.manual_override == override, "AI 未通过的用例需单独选择人工复核通过" if override else "人工复核标记与结论不符")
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
    task.report = {**(task.report or {}), "note": data.note.strip(), "manual_override": override}
    # Existing services commit the decision and formal execution together. Never use review time as test time.
    labels = {"passed": "通过", "blocked": "执行阻塞", "review": "需复核"}
    conclusion = data.note.strip() or task.report.get("message") or labels[task.state]
    if override:
        original = "需复核" if task.state == "review" else "执行阻塞"
        conclusion = f"人工复核通过（AI 原结果为{original}）" + (f" · {data.note.strip()}" if data.note.strip() else "")
    actual = f"AI 任务 #{task.id} · {conclusion}"
    steps = [{"step": plain(case.steps_content) or plain(case.title), "expected": plain(case.expected_result),
              "actual": actual, "result": data.result, "agent_task_id": task.id,
              "agent_has_image": bool(task.report.get("image"))}]
    when = task.started or task.created
    if run:
        update_test_run_case(db, member.id, TestRunCaseUpdate(tester_id=actor.id, execute_time=when,
                             steps_result_json=steps), actor_id=actor.id)
    else:
        create_test_case_execution(db, case.id, TestCaseExecutionCreate(executor_id=actor.id,
                                   execute_time=when, steps_result_json=steps))
    if data.result == "failed" and task.report.get("auto_bug"):
        log = db.query(TestCaseExecutionLog).filter_by(test_case_id=case.id, test_run_id=task.run_id).order_by(
            TestCaseExecutionLog.id.desc()).first()
        try:
            check(log and f"AI 任务 #{tid} ·" in str(log.steps_result_json), "执行记录已更新")
            bug = create_bug_from_test_case(db, case.id, BugFromTestCaseRequest(
                execution_id=log.id, title=("[AI 回归] " + task.title)[:150]), actor)
            task.report = {**task.report, "bug_id": bug.id}
        except HTTPException as exc:
            db.rollback()
            task.report = {**task.report, "bug_error": str(exc.detail)[:300]}
        db.commit()
    return {**public(task), "bug_id": task.report.get("bug_id"), "bug_error": task.report.get("bug_error")}


class Regression(BaseModel):
    account_id: int | None = Field(None, gt=0)
    environment_id: int
    node_id: int
    run_id: int
    gate: bool = False


def project_check(db, pid):
    check(db.query(Project.id).filter_by(id=pid, deleted=0).first(), "项目不可用", 404)


@app.get(PREFIX + "/settings/{pid}")
def settings(pid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    project_check(db, pid)
    row = db.get(Settings, pid)
    options = Config.model_validate(row.options if row else {}).model_dump(mode="json", exclude={"login"})
    return dict(accounts=[a.public() for a in db.query(Account).join(Node, Node.id == Account.node_id).filter(
                    Node.project_id == pid, Node.digest.isnot(None))],
                options=options, has_login=bool(row and row.login),
                nodes=[dict(id=n.id, name=n.name, target=n.target) for n in db.query(Node).filter_by(
                    project_id=pid).filter(Node.digest.isnot(None))],
                environments=[dict(id=e.id, name=e.name, job_id=e.job_id) for e in db.query(
                    DeliveryEnvironment).filter_by(project_id=pid, kind="test", enabled=True)],
                runs=[dict(id=r.id, name=r.name) for r in db.query(TestRun).filter_by(
                    project_id=pid, deleted=0).filter(TestRun.status != "finished")],
                rules=[dict(account_id=rule_account(db, r), environment_id=r.environment_id, node_id=r.node_id, run_id=r.run_id,
                            gate=bool(r.gate), deployment=r.last_id, error=r.error, batch=r.batch)
                       for r in db.query(Rule).filter_by(project_id=pid)])


@app.put(PREFIX + "/settings/{pid}")
def configure(pid: int, data: Config, actor=Depends(require_system_admin), db=Depends(get_db)):
    project_check(db, pid)
    if data.target:
        check(db.query(Node).filter_by(project_id=pid, target=str(data.target)).filter(
            Node.digest.isnot(None)).first(), "请选择项目内有效测试环境的地址")
    save_settings(db, pid, data)
    return {"saved": True}


@app.put(PREFIX + "/settings/{pid}/regression")
def regression(pid: int, data: Regression, actor=Depends(require_system_admin), db=Depends(get_db)):
    project_check(db, pid)
    service, model = resolve(db, data.node_id)
    check(service and service.enabled and model and model.enabled, "请先配置测试环境的服务和模型")
    env = db.query(DeliveryEnvironment).filter_by(id=data.environment_id, project_id=pid, enabled=True,
                                                  kind="test").with_for_update().first()
    check(env, "只支持当前项目的测试环境")
    check(db.query(Node).filter_by(id=data.node_id, project_id=pid).filter(Node.digest.isnot(None)).first(),
          "测试环境不可用")
    run = _locked_mutable_test_run(db, data.run_id)
    check(run.project_id == pid and 0 < db.query(TestRunCase).filter_by(test_run_id=run.id).count() <= 100,
          "请选择当前项目包含 1 到 100 条用例的未完成测试单")
    check(not db.get(Rule, env.id), "该测试环境已配置回归策略")
    last = db.query(func.max(Deployment.id)).filter_by(environment_id=env.id, status="success").scalar()
    if data.account_id:
        selected_account(db, data.node_id, data.account_id)
        db.add(RuleAccount(environment_id=env.id, account_id=data.account_id))
    db.add(Rule(project_id=pid, environment_id=env.id, actor_id=actor.id, node_id=data.node_id,
                run_id=run.id, gate=int(data.gate), first_id=(last or 0) + 1))
    db.commit()
    return {"saved": True}


@app.delete(PREFIX + "/settings/{pid}/regression/{eid}")
def disable(pid: int, eid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    rule = db.query(Rule).filter_by(project_id=pid, environment_id=eid).with_for_update().first()
    check(rule, "策略不存在", 404)
    if rule.batch:
        for task in db.query(Task).filter(Task.batch == rule.batch, Task.state.in_(ACTIVE)).with_for_update():
            cancel_remote(db, task)
            task.state = "cancelled"
    db.query(RuleAccount).filter_by(environment_id=eid).delete()
    db.delete(rule)
    db.commit()
    return {"disabled": True}


@app.post(PREFIX + "/settings/{pid}/regression/{eid}/retry")
def rerun(pid: int, eid: int, actor=Depends(require_system_admin), db=Depends(get_db)):
    rule = db.query(Rule).filter_by(project_id=pid, environment_id=eid).with_for_update().first()
    env = db.get(DeliveryEnvironment, eid)
    check(rule and rule.batch and env and env.current_deployment_id == rule.last_id
          and not env.pending_deployment_id, "当前部署不支持重新调度")
    tasks = db.query(Task).filter_by(batch=rule.batch).with_for_update().all()
    check(tasks and not any(t.state in ACTIVE for t in tasks)
          and any(t.state != "passed" or t.decision in ("failed", "blocked") for t in tasks),
          "仅允许重跑已结束且存在未通过结果的批次")
    _locked_mutable_test_run(db, rule.run_id)
    rule.batch = rule.last_id = rule.error = None
    rule.actor_id = actor.id
    db.commit()
    return {"scheduled": True}


def verify_deployment(db, task):
    did = (task.report or {}).get("deployment")
    if did:
        env = db.query(DeliveryEnvironment).filter_by(project_id=task.project_id, current_deployment_id=did,
                                                       enabled=True, kind="test").first()
        rule = db.get(Rule, env.id) if env else None
        check(env and not env.pending_deployment_id and rule and rule.batch == task.batch,
              "部署或回归策略已变化，请重新执行")


def rule_account(db, rule):
    link = db.get(RuleAccount, rule.environment_id)
    return link.account_id if link else None


def schedule(db, node):
    rules = db.query(Rule).filter_by(project_id=node.project_id, node_id=node.id).with_for_update().all()
    for rule in rules:
        env = db.get(DeliveryEnvironment, rule.environment_id)
        if not env or not env.enabled or env.kind != "test" or env.project_id != node.project_id or env.pending_deployment_id:
            continue
        did = env.current_deployment_id
        if not did or did < rule.first_id or did == rule.last_id:
            continue
        deployment = db.get(Deployment, did)
        if not deployment or deployment.action != "deploy" or deployment.status != "success":
            continue
        try:
            with db.begin_nested():
                actor = db.query(User).filter_by(id=rule.actor_id, deleted=0, is_active=True, is_system_admin=True).first()
                check(actor, "策略创建人已失去管理员权限")
                run = _locked_mutable_test_run(db, rule.run_id)
                release = db.get(DeliveryRelease, deployment.release_id)
                check(release and release.project_id == node.project_id and deployment.environment_id == env.id
                      and (not release.iteration_id or release.iteration_id == run.iteration_id), "发布项目或迭代不匹配")
                ids = [c.test_case_id for c in db.query(TestRunCase).filter_by(test_run_id=run.id)]
                check(0 < len(ids) <= 100, "回归测试单需包含 1 到 100 条用例")
                enqueue_tasks(Submission(node_id=node.id, run_id=run.id, case_ids=ids,
                                         account_id=rule_account(db, rule)), actor, db, rule, deployment)
        except HTTPException as exc:
            rule.error = str(exc.detail)[:250]


def cancel_remote(db, task):
    rid = (task.report or {}).get("remote_id")
    if task.state == "running" and rid:
        service, _ = resolve(db, task.node_id)
        try:
            call(service, "/api/cancel/" + rid, {})
        except (httpx.HTTPError, ValueError, InvalidToken):
            raise HTTPException(503, "Agent 未确认取消，请核对服务后重试")


def submit_next(nid):
    with SessionLocal() as db:
        node = db.get(Node, nid)
        payload = claim(db, node)
        if not payload:
            return
        service, _ = resolve(db, nid)
        current = db.get(Task, payload["id"])
        if not service or current.state != "running" or current.report.get("remote_id") != payload["request_id"]:
            return
        aid = current.report.get("account_id")
        if aid:
            try:
                account = selected_account(db, nid, aid)
                payload["runtime"]["login"] = authenticate(db, account, payload["target"], service, "auto")
                current = db.get(Task, payload["id"], populate_existing=True)
                if current.state != "running" or current.report.get("remote_id") != payload["request_id"]:
                    return
                verify_deployment(db, current)
            except HTTPException as exc:
                db.rollback()
                current = db.get(Task, payload["id"], with_for_update=True)
                if current.state == "running" and current.report.get("remote_id") == payload["request_id"]:
                    current.state = "blocked"
                    current.report = {**current.report, "message": str(exc.detail)}
                    db.commit()
                return
        else:
            db.expunge(service)
    try:
        reply = call(service, "/api/execute", payload)
        if reply.get("request_id") != payload["request_id"]:
            raise ValueError()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 429:
            return  # Query by request ID before assuming submission failed.
        with SessionLocal() as db:
            task = db.get(Task, payload["id"], with_for_update=True)
            if task.state == "running" and task.report["remote_id"] == payload["request_id"]:
                task.state, task.started = "queued", None
                db.commit()
    except (httpx.HTTPError, ValueError, InvalidToken):
        pass  # A timeout can still mean accepted. Only poll, never repeat blindly.


def poll(tid):
    with SessionLocal() as db:
        task = db.get(Task, tid)
        if not task or task.state != "running":
            return
        rid = (task.report or {}).get("remote_id")
        service, _ = resolve(db, task.node_id)
        if not rid or not service:
            return
        attempt, nid = task.report.get("attempt", 0), task.node_id
        db.expunge(service)
    try:
        result = call(service, "/api/result/" + rid)
        if result.get("request_id") != rid:
            return
        data = Progress.model_validate({**result, "attempt": attempt})
    except (httpx.HTTPError, ValueError, InvalidToken):
        return
    with SessionLocal() as db:
        progress(tid, data, db.get(Node, nid), db)


def prepare(nid):
    with SessionLocal() as db:
        node = db.get(Node, nid)
        expire(db, nid)
        schedule(db, node)
        db.commit()


def health(cid):
    with SessionLocal() as db:
        test_connection(db, connection(db, cid))


def dispatch(stop):
    from concurrent.futures import ThreadPoolExecutor
    pending = {}

    def start(fn, key):
        previous = pending.get((fn, key))
        if not previous or previous.done():
            pending[fn, key] = (send_pool if fn == submit_next else pool).submit(fn, key)

    with ThreadPoolExecutor(max_workers=6) as pool, ThreadPoolExecutor(max_workers=4) as send_pool:
        while not stop.wait(2):
            try:
                for key, job in list(pending.items()):
                    if job.done():
                        del pending[key]
                        if job.exception():
                            logging.warning("Automation %s failed for %s", key[0].__name__, key[1])
                with SessionLocal() as db:
                    for cid, checked in db.query(Connection.id, Connection.checked).filter_by(kind="service", enabled=True):
                        if not checked or checked < datetime.now() - timedelta(seconds=20):
                            start(health, cid)
                    for tid, in db.query(Task.id).filter_by(state="running"):
                        start(poll, tid)
                    for nid, in db.query(Node.id).filter(Node.digest.isnot(None)):
                        start(prepare, nid)
                    for nid, in db.query(Task.node_id).filter_by(state="queued").distinct():
                        start(submit_next, nid)
            except Exception:
                logging.exception("Automation dispatcher unavailable")
