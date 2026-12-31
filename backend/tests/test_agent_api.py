import base64

import pytest
import httpx
from app import agent_api as agent
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from app.agent_api import app, PREFIX, Task
from test_delivery_flow import delivery, environment, create_release, deploy, complete, remote, git_remote
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.test_case import TestCase as Case
from app.models.test_case_execution import TestCaseExecutionLog as Log
from app.models.test_run import TestRun as Run, TestRunCase as Member
from test_configured_work_item_review_api import _configured_item


@pytest.fixture(autouse=True)
def remote_agent(monkeypatch):
    monkeypatch.setattr(agent, "dispatch", lambda stop: None)
    def request(method, url, **kwargs):
        assert not kwargs["follow_redirects"]
        assert kwargs["headers"]["Authorization"] == "Bearer fixture-key"
        if url.endswith("/health"):
            reply = dict(service="TestCaseAgent", protocol=1, capacity=2)
        elif url.endswith("/models"):
            reply = dict(data=[dict(id="demo")])
        elif url.endswith("/login"):
            request.login = kwargs["json"]
            reply = dict(state=dict(cookies=[], origins=[dict(origin="https://qa.example.org",
                localStorage=[dict(name="session", value="session-fixture")])]))
        elif url.endswith("/execute"):
            request.last = kwargs["json"]
            request.target_service = url
            reply = dict(request_id=request.last["request_id"])
        elif "/cancel/" in url:
            request.cancelled = url.split("/")[-1]
            reply = {}
        else:
            reply = dict(request_id=url.split("/")[-1], **request.result)
        return httpx.Response(200, json=reply, request=httpx.Request(method, url))
    monkeypatch.setattr(httpx, "request", request)


def register(api, pid, name, target):
    ids = {}
    for kind, url in (("service", f"http://agent-{pid}.example.org"), ("model", "http://model.example.org:3006/v1")):
        data = dict(kind=kind, name=name, url=url, secret="fixture-key")
        if kind == "model":
            data.update(model="demo", default_model=True)
        res = api.post("/connections", json=data)
        assert res.is_success and "fixture-key" not in res.text, res.text
        cid = res.json()["id"]
        path = f"/connections/{cid}"
        assert api.put(path, json={**data, "url":"http://other.example.org", "secret":""}).status_code == 422
        assert api.post(path+"/test").json()["online"]
        ids[kind+"_id"] = cid
    result = api.post("/nodes", json=dict(project_id=pid, name=name, target=target, **ids))
    assert result.is_success, result.text
    assert api.delete("/connections/"+str(ids["service_id"])).status_code == 409
    return result.json()


def send(node):
    agent.prepare(node["id"])
    httpx.request.last = {}
    agent.submit_next(node["id"])
    return httpx.request.last


def finish(url, data):
    httpx.request.result = data
    tid = int(url.split("/")[-1])
    agent.poll(tid)
    with SessionLocal() as db:
        return db.get(Task, tid).state


def test_isolated_automation(client):
    pid = _configured_item("task")["project_id"]
    with SessionLocal() as db:
        run = Run(project_id=pid, name="QA", status="planning")
        cases = [Case(project_id=pid, title=str(i), steps_content="<p>打开首页</p>",
                      expected_result="显示标题", test_scopes=[]) for i in range(2)]
        db.add_all([run, *cases])
        db.flush()
        ids = [c.id for c in cases]
        rid = run.id
        db.add_all([Member(test_run_id=rid, test_case_id=i) for i in ids])
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        assert api.get(f"/projects/{pid}").status_code == 401
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        assert api.post("/claim").status_code == 404
        node = register(api, pid, "QA", "https://qa.example.org")
        payload = dict(node_id=node["id"], run_id=rid, case_ids=ids)
        assert api.post("/tasks", json=payload).status_code == 202
        assert api.post("/tasks", json=payload).status_code == 409
        first = send(node)
        assert first["runtime"]["capture"] is True and first["runtime"]["diagnose"]
        assert first["plan_scope"]
        assert "打开首页" in first["test_case"] and "<p>" not in first["test_case"]
        assert send(node) == {}
        path = f"/tasks/{first['id']}"
        done = dict(state="passed", progress=100, steps=[dict(status="success", description="打开首页")])
        shot = b"\xff\xd8\xff\xe0final\xff\xd9"
        done["image"] = base64.b64encode(shot).decode()
        assert finish(path, done) == "passed"
        assert api.get(path).json()["report"]["image"] == done["image"]
        with SessionLocal() as db:
            assert db.get(Run, rid).status == "planning"
            assert not db.query(Log).filter_by(test_run_id=rid).count()
        assert api.post(path+"/confirm", json={"result": "passed"}).status_code == 200
        assert api.post(path+"/confirm", json={"result": "passed"}).status_code == 409
        second = send(node)
        url = f"/tasks/{second['id']}"
        assert finish(url, dict(state="blocked", progress=5)) == "blocked"
        assert api.post(url+"/confirm", json={"result": "passed"}).status_code == 409
        assert api.post(url+"/confirm", json={"result": "blocked"}).is_success
        with SessionLocal() as db:
            assert db.get(Run, rid).status == "running"
            assert db.query(Log).filter_by(test_run_id=rid).count() == 2
            passed, blocked = (db.query(Log).filter_by(test_run_id=rid, test_case_id=i).one() for i in ids)
            assert passed.steps_result_json[0]["agent_task_id"] == first["id"]
            assert done["image"] not in str(passed.steps_result_json)
            assert api.get(f"/executions/{passed.id}/screenshot").content == shot
            assert api.get(f"/executions/{blocked.id}/screenshot").status_code == 204
        single = dict(node_id=node["id"], case_ids=ids[:1])
        assert api.post("/tasks", json=single).is_success
        url = "/tasks/" + str(send(node)["id"])
        assert finish(url, done) == "passed"
        assert api.post(url+"/confirm", json={"result":"passed"}).is_success
        assert api.get(url).json()["decision"] == "passed"
        assert api.post("/tasks", json=single).is_success
        url = "/tasks/" + str(send(node)["id"])
        assert finish(url, done) == "passed"
        with SessionLocal() as db:
            db.get(Case, ids[0]).title = "changed"
            db.commit()
        assert api.post(url+"/confirm", json={"result":"passed"}).status_code == 409
        assert api.post("/tasks", json=single).is_success
        tid = send(node)["id"]
        with SessionLocal() as db:
            db.get(Task, tid).updated = datetime.now() - timedelta(minutes=2)
            db.commit()
        with pytest.raises(agent.HTTPException):
            finish(f"/tasks/{tid}", done)
        assert api.get(f"/tasks/{tid}").json()["state"] == "blocked"
        assert api.post("/tasks", json=single).is_success
        tid = send(node)["id"]
        assert api.post(f"/tasks/{tid}/cancel").is_success
        assert httpx.request.cancelled == httpx.request.last["request_id"]
        assert api.delete(f"/nodes/{node['id']}").is_success


def test_confirmed_execution_screenshot_matches_only_the_original_task(client):
    project = _configured_item("task")
    pid = project["project_id"]
    with SessionLocal() as db:
        cases = [Case(project_id=pid, title=str(i), steps_content="进入首页", test_scopes=[]) for i in range(2)]
        db.add_all(cases)
        db.commit()
        cid, other = [c.id for c in cases]
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        admin = "Bearer " + create_access_token("shuwan.yang")
        api.headers["Authorization"] = admin
        node = register(api, pid, "QA", "https://qa.example.org")
        assert api.post("/tasks", json=dict(node_id=node["id"], case_ids=[cid])).is_success
        tid = send(node)["id"]
        url = f"/tasks/{tid}"
        shot = b"\xff\xd8\xff\xe0last attempt\xff\xd9"
        image = base64.b64encode(shot).decode()
        assert finish(url, dict(state="passed", progress=100, image=image,
                                steps=[dict(status="success", description="进入首页")])) == "passed"
        assert api.post(url + "/confirm", json=dict(result="passed")).is_success
        with SessionLocal() as db:
            log = db.query(Log).filter_by(test_case_id=cid).one()
            path = f"/executions/{log.id}/screenshot"
            step = log.steps_result_json[0]
            assert step["agent_task_id"] == tid and step["agent_has_image"] is True
            assert image not in str(step)
            # Older formal results only recorded the task number in plain text.
            legacy = {key: step[key] for key in ("step", "expected", "result")}
            legacy["actual"] = f"AI 任务 #{tid} · passed"
            log.steps_result_json = [legacy]
            task = db.get(Task, tid)
            task.report = {**task.report, "history": [{"image": "/9j/AA=="}]}
            db.commit()
            response = api.get(path)
            assert response.content == shot and response.headers["content-type"] == "image/jpeg"
            assert "no-store" in response.headers["cache-control"]
            del api.headers["Authorization"]
            assert api.get(path).status_code == 401
            api.headers["Authorization"] = "Bearer " + create_access_token(project["reviewer"])
            assert api.get(path).status_code == 403
            api.headers["Authorization"] = admin
            for key, value in (("test_case_id", other), ("test_run_id", 7), ("test_run_case_id", 7),
                               ("execute_time", log.execute_time + timedelta(seconds=1)),
                               ("executor_id", project["reviewer_id"]), ("result", "failed"),
                               ("steps_result_json", [dict(legacy, actual="手动执行")])):
                prior = getattr(log, key)
                setattr(log, key, value)
                db.commit()
                assert api.get(path).status_code == 404, key
                setattr(log, key, prior)
            task.confirmed_by = None
            db.commit()
            assert api.get(path).status_code == 404
            task.confirmed_by = log.executor_id
            for missing in ("", "not-base64", "PGh0bWw+"):
                task.report = {**task.report, "image": missing}
                db.commit()
                assert api.get(path).status_code == 204


def test_policy_and_deployment(client, delivery):
    pid = delivery.project_id
    env = environment(client, delivery, "stage", "test")
    release = create_release(client, delivery, "qa-agent")
    with SessionLocal() as db:
        run = Run(project_id=pid, name="QA")
        case = Case(project_id=pid, title="Fixture", steps_content="Check {{city}}", test_scopes=[])
        db.add_all([run, case])
        db.flush()
        rid, cid = run.id, case.id
        db.add(Member(test_run_id=rid, test_case_id=cid))
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        path = f"/settings/{pid}"
        assert api.get(path).status_code == 401
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        target = "https://qa.example.org/"
        node = register(api, pid, "QA1", target)
        config = dict(retries=1,
                      auto_bug=True, variables={"city":"Shanghai"}, target=target,
                      login='{"cookies":[],"origins":[]}')
        assert api.put(path, json=config).is_success
        view = api.get(path)
        assert view.json()["has_login"] and "fixture-key" not in view.text and "cookies" not in view.text
        assert api.put(path, json=dict(revision=1, target="https://other.example.org")).status_code == 409
        accounts = path+"/accounts"
        data = dict(node_id=node["id"], name="QA", username="tester", password="secret-fixture", url=target+"login")
        assert api.post(accounts, json={**data, "url":"https://example.org"}).status_code == 422
        result = api.post(accounts, json=data)
        assert result.is_success and "secret-fixture" not in result.text
        aid = result.json()["id"]
        endpoint = accounts + "/" + str(aid)
        assert api.post(endpoint+"/test").json()["ready"]
        assert "state" not in httpx.request.login
        assert api.post(endpoint+"/test").is_success
        assert "state" in httpx.request.login
        assert api.post(endpoint+"/renew").is_success
        assert "state" not in httpx.request.login
        assert "session-fixture" not in api.get(path).text
        assert "secret-fixture" not in api.get(path).text
        with SessionLocal() as db:
            account = db.get(agent.Account, aid)
            assert "secret-fixture" not in account.secret and "session-fixture" not in account.session
        rule = dict(node_id=node["id"], account_id=aid, environment_id=env["id"], run_id=rid, gate=True)
        assert api.put(path+"/regression", json=rule).is_success
        assert api.delete(endpoint).status_code == 409
        assert not send(node)
        dep = deploy(client, release, env)
        complete(client, delivery, dep, "stage")
        task = send(node)
        regression_batches = api.get(f"/batches?project_id={pid}&source=deployment").json()
        assert regression_batches["total"] == 1
        assert regression_batches["items"][0]["deployment"] == dep["id"]
        assert api.get(f"/projects/{pid}?run_id={rid}").json()["preferences"] == []
        assert "session-fixture" in task["runtime"]["login"] and "secret-fixture" not in str(task)
        assert "id" in task, api.get(path).json()["rules"]
        assert task["runtime"]["api_key"] == "fixture-key" and "Shanghai" in task["test_case"]
        assert task["runtime"]["endpoint"] == "http://model.example.org:3006/v1"
        url = f"/tasks/{task['id']}"
        assert task["runtime"]["capture"] is True
        assert finish(url, dict(state="review", progress=10, diagnosis="未跳转", image="/9j/AA==")) == "queued"
        assert send(node)["attempt"] == 1
        done = dict(state="passed", progress=100, attempt=1, steps=[dict(status="success", description="OK")])
        assert finish(url, dict(state="review", progress=10, attempt=1, image="/9j/AQ==")) == "review"
        evidence = api.get(url).json()["report"]
        assert evidence["history"][0]["diagnosis"] == "未跳转"
        assert evidence["history"][0]["image"] == "/9j/AA=="
        assert evidence["image"] == "/9j/AQ=="
        retry = path+"/regression/"+str(env["id"])+"/retry"
        assert api.post(retry).is_success
        replacement = send(node)
        assert replacement["id"] != task["id"]
        assert api.post(url+"/confirm", json={"result":"failed", "note":"old batch"}).status_code == 409
        url = f"/tasks/{replacement['id']}"
        done["attempt"] = 0
        assert api.post(retry).status_code == 409
        assert finish(url, done) == "passed"
        assert not send(node)
        from app.services.agent_policy import release_gate
        from app.models.delivery import Deployment
        from fastapi import HTTPException
        import pytest
        with SessionLocal() as db:
            with pytest.raises(HTTPException):
                release_gate(db, db.get(Deployment, dep["id"]), rid)
        assert api.post(url+"/confirm", json={"result":"passed"}).is_success
        with SessionLocal() as db:
            release_gate(db, db.get(Deployment, dep["id"]), rid)
        assert api.post("/tasks", json=dict(node_id=node["id"], case_ids=[cid])).is_success
        single = send(node)
        url = f"/tasks/{single['id']}"
        assert finish(url, {**done, "attempt":0}) == "passed"
        result = api.post(url+"/confirm", json={"result":"failed", "note":"fixture"})
        assert result.json().get("bug_id"), result.text
        assert api.delete(path+"/regression/"+str(env["id"])).is_success
        assert api.delete(endpoint).is_success

def test_platform_migration(client):
    from app.services.agent_policy import Settings
    from app.core.security import encrypt_integration_secret
    pid = _configured_item("task")["project_id"]
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        assert api.get("/connections").status_code == 401
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        with SessionLocal() as db:
            db.add(Settings(project_id=pid, options=dict(endpoint="http://fixture/v1", model="demo"),
                            api_key=encrypt_integration_secret("fixture-key"), revision=1))
            node = agent.Node(project_id=pid, name="legacy", target="http://fixture/", digest="legacy")
            db.add(node)
            db.commit()
            nid = node.id
            agent.migrate(db, agent.Node)
            agent.migrate(db, agent.Node)
            route = db.get(agent.Route, nid)
            assert route.model_id and not route.service_id
            assert db.get(Settings, pid).api_key is None
            assert db.query(agent.Connection).filter_by(url="http://fixture/v1").count() == 1
        assert "fixture-key" not in api.get("/connections").text
        envs = api.get(f"/projects/{pid}/environments").json()
        assert any(e["id"] == nid and not e["online"] for e in envs)


def test_review_evidence_and_explicit_manual_pass(client):
    pid = _configured_item("task")["project_id"]
    with SessionLocal() as db:
        cases = [Case(project_id=pid, title=name, steps_content="进入首页", expected_result="显示工作台", test_scopes=[])
                 for name in ("定位失误", "计划生成失败")]
        db.add_all(cases)
        db.flush()
        ids = [case.id for case in cases]
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        node = register(api, pid, "QA", "https://qa.example.org/")
        batch_id = api.post("/tasks", json=dict(node_id=node["id"], case_ids=ids)).json()["batch"]
        first = "/tasks/" + str(send(node)["id"])
        assert finish(first, dict(state="review", progress=50, image="/9j/AA==", steps=[
            dict(status="success", description="打开首页", actual="已打开"),
            dict(status="error", description="判断页面", expected="显示其他标题", actual="控件定位失败")])) == "review"
        second = "/tasks/" + str(send(node)["id"])
        assert finish(second, dict(state="blocked", message="没有可执行计划", progress=0)) == "blocked"
        endpoint = "/batches/" + batch_id
        detail = api.get(endpoint)
        assert "/9j/" not in detail.text and "prompt" not in detail.text
        a, b = detail.json()["tasks"]
        assert a["expected"] == "显示工作台" and a["actual"] == "控件定位失败" and a["has_image"]
        assert b["expected"] == "显示工作台" and b["actual"] == "没有可执行计划" and not b["has_image"]
        for url, state in [(first, "review"), (second, "blocked")]:
            assert api.post(url+"/confirm", json=dict(result="passed")).status_code == 409
            assert api.post(url+"/confirm", json=dict(result="failed", manual_override=True, note="不匹配")).status_code == 409
            result = api.post(url+"/confirm", json=dict(result="passed", manual_override=True, note="已在浏览器核对"))
            assert result.is_success, result.text
            assert result.json()["state"] == state and result.json()["decision"] == "passed"
            original = api.get(url).json()
            assert original["report"]["manual_override"] is True
            assert original["report"]["note"] == "已在浏览器核对" and original["confirmed_by"]
            assert api.post(url+"/confirm", json=dict(result="passed", manual_override=True)).status_code == 409
        assert api.get(first).json()["report"]["image"] == "/9j/AA=="
        detail = api.get(endpoint).json()
        assert detail["pending"] == 0 and detail["decisions"]["passed"] == 2
        assert detail["counts"]["passed"] == 0 and detail["counts"]["review"] == detail["counts"]["blocked"] == 1
        with SessionLocal() as db:
            logs = db.query(Log).filter(Log.test_case_id.in_(ids)).all()
            assert len(logs) == 2 and all("人工复核通过" in str(log.steps_result_json) for log in logs)


def test_step_heading_with_empty_precondition():
    case = Case(id=1, title="示例", precondition="", steps_content="1.点击目录<br>2.查看详情", expected_result="进入详情")
    assert "前置条件：无\n用例步骤：\n1.点击目录\n2.查看详情\n预期结果：进入详情" in agent.prompt(case, "http://localhost/")
    assert agent.case_spec(case) == dict(version=1, title="示例", precondition="",
        steps_content="1.点击目录\n2.查看详情", steps=[], expected_result="进入详情")


def test_structured_steps_preserve_expectations_and_variables():
    case = Case(id=2, title="批量删除", precondition="<p>登录 {{site}}</p>", steps_json={"steps": [
        {"step": "进入 {{site}}", "expected": "<b>显示列表</b>"},
        {"description": "勾选两行", "expected_result": "已选择两行"}]}, expected_result="出现批量删除按钮")
    spec = agent.case_spec(case, {"site": "演示"})
    assert spec == dict(version=1, title="批量删除", precondition="登录 演示", steps_content="",
        steps=[dict(description="进入 演示", expected="显示列表"), dict(description="勾选两行", expected="已选择两行")],
        expected_result="出现批量删除按钮")
    assert "进入 演示\n预期结果：显示列表\n勾选两行\n预期结果：已选择两行" in agent.prompt(
        case, "https://example.org", {"site": "演示"})
    with pytest.raises(agent.HTTPException, match="site"):
        agent.case_spec(case, {})


def test_multi_system_batch_and_history(client):
    item = _configured_item("task")
    pid = item["project_id"]
    with SessionLocal() as db:
        run = Run(project_id=pid, name="联合验收")
        cases = [Case(project_id=pid, title=name, steps_content="进入系统", test_scopes=[])
                 for name in ("档案查询", "会议通知", "订单")]
        db.add_all([run, *cases])
        db.flush()
        rid, ids = run.id, [c.id for c in cases]
        db.add_all(Member(test_run_id=rid, test_case_id=cid) for cid in ids)
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        assert api.get("/batches").status_code == 401
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        node = register(api, pid, "档案", "https://qa.example.org/")
        nid = node["id"]
        setup = api.get(f"/projects/{pid}/environments").json()[0]
        second = api.post("/nodes", json={**setup, "project_id": pid, "name": "会议",
                                         "target": "https://meeting.example.org/"}).json()
        sid = second["id"]
        account = api.post(f"/settings/{pid}/accounts", json=dict(
            node_id=nid, name="查询员", username="reader", password="secret-fixture",
            url="https://qa.example.org/login")).json()["id"]
        routes = [dict(case_id=ids[0], node_id=nid, account_id=account),
                  dict(case_id=ids[1], node_id=sid), dict(case_id=ids[2], node_id=nid)]
        data = dict(case_ids=ids, run_id=rid, routes=routes)
        assert api.post("/tasks", json={"case_ids": [0], "node_id": nid}).status_code == 422
        assert api.post("/tasks", json={**data, "node_id": nid}).status_code == 409
        with SessionLocal() as db:
            foreign = agent.Node(name="其他项目", target="https://other.example.org/",
                                 digest=f"other-{pid}", project_id=pid + 1000000)
            db.add(foreign)
            db.flush()
            foreign_id = foreign.id
            db.commit()
        for bad in (routes[:-1], [*routes[:2], routes[0]], [*routes[:2], dict(case_id=9999999, node_id=nid)],
                    [*routes[:2], dict(case_id=ids[2], node_id=foreign_id)],
                    [*routes[:2], dict(case_id=ids[2], node_id=sid, account_id=account)],
                    [*routes[:2], dict(case_id=ids[2], node_id=9999999)]):
            assert api.post("/tasks", json={**data, "routes": bad}).status_code == 409
        with SessionLocal() as db:
            assert db.query(Task).filter_by(project_id=pid).count() == 0
        added = api.post("/tasks", json=data)
        assert added.status_code == 202, added.text
        batch = added.json()["batch"]
        endpoint = "/batches/" + batch
        index = f"/batches?project_id={pid}"
        queued = api.get(index).json()
        assert queued["total"] == 1
        row = queued["items"][0]
        assert row["source"] == "run" and row["title"] == "联合验收"
        assert row["state"] == "queued" and row["total"] == 3 and row["summary"] is None
        assert set(row["environments"]) == {"档案", "会议"}
        assert api.get(index + "&case_id=" + str(ids[1])).json()["items"][0]["total"] == 3
        assert api.get(index + "&source=case").json()["total"] == 0
        assert api.get(index + "&status=finished").json()["total"] == 0
        assert api.get(index + "&status=queued").json()["total"] == 1
        assert api.get(index + "&keyword=会议通知").json()["items"][0]["total"] == 3
        start = send(node)
        assert "session-fixture" in start["runtime"]["login"]
        assert start["target"] == "https://qa.example.org/"
        assert api.get(endpoint).json()["state"] == "running"
        assert not send(second)  # both environments share a service with capacity one
        first_path = f"/tasks/{start['id']}"
        assert finish(first_path, dict(state="running", progress=60)) == "running"
        assert api.get(endpoint).json()["progress"] == 20
        assert finish(first_path, dict(state="passed", progress=100, image="/9j/AA==",
                      steps=[dict(status="success", description="完成")])) == "passed"
        other = send(second)
        assert "login" not in other["runtime"]
        assert other["target"] == "https://meeting.example.org/"
        assert "打开 https://meeting.example.org/" in other["test_case"]
        assert finish(f"/tasks/{other['id']}", dict(state="review", progress=45, message="按钮缺失",
                      diagnosis="核对当前账号权限", image="/9j/AQ==")) == "review"
        partial = api.get(endpoint).json()
        assert partial["completed"] == 2 and partial["summary"] is None
        assert api.post("/tasks/" + str(partial["tasks"][-1]["id"]) + "/cancel").is_success
        result = api.get(endpoint)
        assert result.is_success
        assert all(x not in result.text for x in ["/9j/", "secret-fixture", "session-fixture", "fixture-key", "prompt"])
        report = result.json()
        assert report["state"] == "finished" and report["completed"] == 3
        assert report["counts"]["passed"] == report["counts"]["review"] == report["counts"]["cancelled"] == 1
        assert report["pending"] == 2 and report["decisions"]["failed"] == 0
        assert "需复核" in report["summary"] and "核对当前账号权限" in report["tasks"][1]["reason"]
        assert report["tasks"][0]["account_name"] == "查询员"
        assert api.get(index + "&status=pending").json()["total"] == 1
        assert api.post(first_path + "/confirm", json={"result": "failed", "note": "人工核对不符"}).is_success
        confirmed = api.get(endpoint).json()
        assert confirmed["pending"] == 1 and confirmed["decisions"]["failed"] == 1
        assert confirmed["tasks"][0]["reason"] == "人工核对不符"
        single = dict(node_id=sid, case_ids=[ids[0]], remember=False)
        assert api.post("/tasks", json=single).is_success
        pages = api.get(index + "&page_size=1").json()
        assert pages["total"] == 2 and pages["items"][0]["source"] == "case"
        assert api.get(index + "&page_size=1&page=2").json()["items"][0]["batch"] == batch
        prefs = api.get(f"/projects/{pid}?run_id={rid}&include_tasks=false").json()
        assert not prefs["tasks"]
        assert sorted(prefs["preferences"], key=lambda x: x["case_id"]) == [
            {**r, "account_id": r.get("account_id")} for r in routes]
        api.headers["Authorization"] = "Bearer " + create_access_token(item["developer"])
        assert api.get("/batches").json()["total"] == 0
        assert api.get(endpoint).status_code == 404
        assert api.get(f"/projects/{pid}?run_id={rid}").status_code == 403
        with SessionLocal() as db:
            db.get(agent.Project, pid).owner_id = db.query(agent.User.id).filter_by(username=item["developer"]).scalar()
            db.commit()
        assert api.get(index).json()["total"] == 2
        assert api.get(f"/projects/{pid}?run_id={rid}").json()["preferences"] == []


def test_history_keeps_old_batches_whole_and_closed_runs_read_only(client):
    pid = _configured_item("task")["project_id"]
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        with SessionLocal() as db:
            actor = db.query(agent.User).filter_by(username="shuwan.yang").one()
            run = Run(project_id=pid, name="旧版测试单", status="finished")
            db.add(run)
            db.flush()
            for batch, size in (("old", 100), ("other", 3)):
                for i in range(size):
                    db.add(Task(batch=f"{pid}-{batch}", node_id=98888, case_id=i+1, project_id=pid,
                                actor_id=actor.id, title=f"历史用例 {i}", run_id=run.id, snapshot="old",
                                prompt="private", mode="headless", report={"image": "fixture-image"},
                                state="blocked" if batch == "old" else "cancelled"))
            db.commit()
        url = f"/batches?project_id={pid}"
        result = api.get(url)
        assert result.is_success and "fixture-image" not in result.text and "private" not in result.text
        cancelled, historical = result.json()["items"]
        assert cancelled["state"] == "cancelled" and cancelled["pending"] == 0
        assert historical["title"] == "旧版测试单" and historical["progress"] == 100
        assert historical["run_closed"] and historical["pending"] == 0
        assert "仅供查看" in historical["summary"]
        assert api.get(url + "&status=pending").json()["total"] == 0
        assert api.get(url + "&status=cancelled").json()["total"] == 1
        assert api.get(url + "&status=issues").json()["total"] == 1
        assert api.get(url + "&case_id=99").json()["items"][0]["total"] == 100
        assert len(api.get(f"/batches/{pid}-old").json()["tasks"]) == 100
        assert api.get(url + "&page_size=5000").status_code == 422


def test_independent_services_and_models_share_one_batch(client):
    pid = _configured_item("task")["project_id"]
    with SessionLocal() as db:
        run = Run(project_id=pid, name="跨系统")
        cases = [Case(project_id=pid, title=name, steps_content="查看列表", test_scopes=[])
                 for name in ("档案", "会议")]
        db.add_all([run, *cases])
        db.flush()
        rid, ids = run.id, [c.id for c in cases]
        db.add_all(Member(test_run_id=rid, test_case_id=cid) for cid in ids)
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        api.headers["Authorization"] = "Bearer " + create_access_token("shuwan.yang")
        a = register(api, pid, "档案", "https://qa.example.org/")
        base = f"http://agent-b-{pid}.example.org"
        service = api.post("/connections", json=dict(kind="service", name="B", url=base, secret="fixture-key")).json()
        model = api.post("/connections", json=dict(kind="model", name="B", model="demo-b",
                         url="http://model-b.example.org/v1", secret="fixture-key")).json()
        b = api.post("/nodes", json=dict(project_id=pid, name="会议", service_id=service["id"],
                     model_id=model["id"], target="https://meeting.example.org/")).json()
        data = dict(case_ids=ids, run_id=rid, routes=[dict(case_id=cid, node_id=node["id"])
                                                     for cid, node in zip(ids, (a, b))])
        assert api.post("/tasks", json=data).status_code == 409  # B has not passed its health check
        assert api.get(f"/batches?project_id={pid}").json()["total"] == 0
        assert api.post(f"/connections/{service['id']}/test").json()["online"]
        batch = api.post("/tasks", json=data).json()["batch"]
        first = send(a)
        assert httpx.request.target_service == f"http://agent-{pid}.example.org/api/execute"
        second = send(b)
        assert httpx.request.target_service == base + "/api/execute"
        assert first["runtime"]["model"] == "demo" and second["runtime"]["model"] == "demo-b"
        assert second["runtime"]["endpoint"] == "http://model-b.example.org/v1"
        assert api.get(f"/batches/{batch}").json()["counts"]["running"] == 2
        for payload in (first, second):
            assert finish(f"/tasks/{payload['id']}", dict(state="passed", progress=100,
                          steps=[dict(status="success", description="完成")])) == "passed"
        result = api.get(f"/batches/{batch}").json()
        assert "AI 通过 2 条" in result["summary"]
        assert result["pending"] == 2 and result["decisions"]["passed"] == 0


def test_case_library_cross_project_batch_and_permissions(client):
    first, second = _configured_item("task"), _configured_item("task")
    p1, p2 = first["project_id"], second["project_id"]
    with SessionLocal() as db:
        db.get(agent.Project, p1).owner_id = first["reviewer_id"]
        cases = [Case(project_id=pid, title=title, steps_content="打开 {{system}}", test_scopes=[])
                 for pid, title in [(p1, "档案查询"), (p2, "会议管理"), (p1, "档案维护")]]
        db.add_all(cases)
        db.flush()
        a, b, c = [case.id for case in cases]
        db.commit()
    with TestClient(app, base_url="http://testserver"+PREFIX) as api:
        admin = "Bearer " + create_access_token("shuwan.yang")
        owner = "Bearer " + create_access_token(first["reviewer"])
        api.headers["Authorization"] = admin
        left = register(api, p1, "档案站点", "https://qa.example.org/")
        selection = dict(case_ids=[a, b])
        options = api.post("/case-options", json=selection)
        assert options.is_success, options.text
        projects = {p["id"]: p for p in options.json()["projects"]}
        assert projects[p1]["nodes"][0]["id"] == left["id"] and projects[p2]["nodes"] == []
        right = register(api, p2, "会议站点", "https://meeting.example.org/")
        for pid, system in [(p1, "A"), (p2, "B")]:
            assert api.put(f"/settings/{pid}", json={"variables": {"system": system}}).is_success
        account = api.post(f"/settings/{p1}/accounts", json=dict(
            node_id=left["id"], name="档案员", username="reader", password="secret-fixture",
            url="https://qa.example.org/login")).json()["id"]
        routes = [dict(case_id=a, node_id=left["id"], account_id=account), dict(case_id=b, node_id=right["id"])]
        payload = {**selection, "routes": routes}
        api.headers["Authorization"] = owner
        assert api.post("/case-options", json=selection).status_code == 403
        assert api.post("/tasks", json=payload).status_code == 403
        api.headers["Authorization"] = admin
        assert api.post("/tasks", json={**selection, "node_id": left["id"]}).status_code == 409
        swapped = [dict(case_id=a, node_id=right["id"]), dict(case_id=b, node_id=left["id"])]
        assert api.post("/tasks", json={**selection, "routes": swapped}).status_code == 409
        assert api.post("/tasks", json={**selection, "routes": [routes[0], {**routes[1], "account_id": account}]}).status_code == 409
        assert api.post("/case-options", json=dict(case_ids=[a, a])).status_code == 409
        assert api.post("/case-options", json=dict(case_ids=list(range(1, 102)))).status_code == 422
        with SessionLocal() as db:
            assert not db.query(Task.id).filter(Task.project_id.in_([p1, p2])).first()
        created = api.post("/tasks", json=payload)
        assert created.status_code == 202 and created.json()["count"] == 2
        batch = created.json()["batch"]
        assert api.post("/tasks", json=payload).status_code == 409
        assert api.post("/tasks", json=dict(case_ids=[a], node_id=left["id"])).status_code == 409
        options = api.post("/case-options", json=selection)
        assert "fixture-key" not in options.text and "secret-fixture" not in options.text
        projects = {p["id"]: p for p in options.json()["projects"]}
        assert projects[p1]["accounts"] == [dict(id=account, name="档案员", node_id=left["id"])]
        assert projects[p1]["preferences"] == [routes[0]]
        assert projects[p2]["preferences"] == [{**routes[1], "account_id": None}]
        path = f"/batches/{batch}"
        result = api.get(path).json()
        assert result["total"] == 2 and result["source"] == "library" and not result["run_id"]
        assert [t["project_id"] for t in result["tasks"]] == [p1, p2]
        assert len({t["project_name"] for t in result["tasks"]}) == 2
        assert api.get(f"/batches?source=case&project_id={p1}").json()["total"] == 0
        assert api.get(f"/batches?source=library&project_id={p2}").json()["items"][0]["total"] == 2
        assert api.get(f"/batches?project_id={p2}&case_id={a}").json()["total"] == 0
        x, y = send(left), send(right)
        assert "打开 A" in x["test_case"] and "打开 B" in y["test_case"]
        assert x["case_spec"]["steps_content"] == "打开 A"
        assert y["case_spec"]["steps_content"] == "打开 B"
        assert x["case_spec"]["title"] == "档案查询"
        assert "session-fixture" not in str(x["case_spec"])
        assert x["runtime"]["login"] and "login" not in y["runtime"]
        x_path, y_path = f"/tasks/{x['id']}", f"/tasks/{y['id']}"
        assert finish(x_path, dict(state="passed", progress=100,
                      steps=[dict(description="进入系统", status="success")])) == "passed"
        assert api.get(f"/batches?project_id={p1}&status=running").json()["total"] == 1
        api.headers["Authorization"] = owner
        limited = api.get(path)
        assert limited.json()["total"] == 1 and limited.json()["source"] == "library"
        assert "会议管理" not in limited.text and "会议站点" not in limited.text
        assert api.get(y_path).status_code == 403
        assert api.get(f"/batches?project_id={p2}").json()["total"] == 0
        assert api.post(x_path + "/confirm", json={"result": "passed"}).is_success
        api.headers["Authorization"] = admin
        assert finish(y_path, dict(state="blocked", progress=20, message="需要授权")) == "blocked"
        assert "执行阻塞 1 条" in api.get(path).json()["summary"]
        with SessionLocal() as db:
            assert db.query(Log).filter_by(test_case_id=a, test_run_id=None).count() == 1
            assert not db.query(Run.id).filter(Run.project_id.in_([p1, p2])).first()
        same_project = api.post("/tasks", json=dict(case_ids=[a, c], node_id=left["id"]))
        assert same_project.status_code == 202
        assert api.get(f"/batches/{same_project.json()['batch']}").json()["total"] == 2
