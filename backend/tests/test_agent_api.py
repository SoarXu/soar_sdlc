from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from app.agent_api import app, PREFIX, Task
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.test_case import TestCase as Case
from app.models.test_case_execution import TestCaseExecutionLog as Log
from app.models.test_run import TestRun as Run, TestRunCase as Member
from test_configured_work_item_review_api import _configured_item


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
        node = api.post("/nodes", json=dict(project_id=pid, name="QA", target="https://qa.example.org")).json()
        worker = {"X-Agent-Token": node["token"]}
        assert api.post("/claim", headers={"X-Agent-Token": "x"*40}).status_code == 403
        payload = dict(node_id=node["id"], run_id=rid, case_ids=ids)
        assert api.post("/tasks", json=payload).status_code == 409
        assert api.post("/claim", headers=worker).json() == {}
        assert api.post("/tasks", json=payload).status_code == 202
        assert api.post("/tasks", json=payload).status_code == 409
        first = api.post("/claim", headers=worker).json()
        assert "打开首页" in first["test_case"] and "<p>" not in first["test_case"]
        assert api.post("/claim", headers=worker).json() == {}
        path = f"/tasks/{first['id']}"
        done = dict(state="passed", progress=100, steps=[dict(status="success", description="打开首页")])
        assert api.post(path+"/progress", headers=worker, json=done).status_code == 200
        with SessionLocal() as db:
            assert db.get(Run, rid).status == "planning"
            assert not db.query(Log).filter_by(test_run_id=rid).count()
        assert api.post(path+"/confirm", json={"result": "passed"}).status_code == 200
        assert api.post(path+"/confirm", json={"result": "passed"}).status_code == 409
        second = api.post("/claim", headers=worker).json()
        url = f"/tasks/{second['id']}"
        assert api.post(url+"/progress", headers=worker, json=dict(state="blocked", progress=5)).is_success
        assert api.post(url+"/confirm", json={"result": "passed"}).status_code == 409
        assert api.post(url+"/confirm", json={"result": "blocked"}).is_success
        with SessionLocal() as db:
            assert db.get(Run, rid).status == "running"
            assert db.query(Log).filter_by(test_run_id=rid).count() == 2
        single = dict(node_id=node["id"], case_ids=ids[:1])
        assert api.post("/tasks", json=single).is_success
        url = "/tasks/" + str(api.post("/claim", headers=worker).json()["id"])
        assert api.post(url+"/progress", headers=worker, json=done).is_success
        assert api.post(url+"/confirm", json={"result":"passed"}).is_success
        assert api.get(url).json()["decision"] == "passed"
        assert api.post("/tasks", json=single).is_success
        url = "/tasks/" + str(api.post("/claim", headers=worker).json()["id"])
        assert api.post(url+"/progress", headers=worker, json=done).is_success
        with SessionLocal() as db:
            db.get(Case, ids[0]).title = "changed"
            db.commit()
        assert api.post(url+"/confirm", json={"result":"passed"}).status_code == 409
        assert api.post("/tasks", json=single).is_success
        tid = api.post("/claim", headers=worker).json()["id"]
        with SessionLocal() as db:
            db.get(Task, tid).updated = datetime.now() - timedelta(minutes=2)
            db.commit()
        assert api.post(f"/tasks/{tid}/progress", headers=worker, json=done).status_code == 409
        assert api.get(f"/tasks/{tid}").json()["state"] == "blocked"
        assert api.post("/tasks", json=single).is_success
        tid = api.post("/claim", headers=worker).json()["id"]
        assert api.post(f"/tasks/{tid}/cancel").is_success
        assert api.post(f"/tasks/{tid}/progress", headers=worker, json=done).status_code == 409
        assert api.delete(f"/nodes/{node['id']}").is_success
        assert api.post("/claim", headers=worker).status_code == 403
