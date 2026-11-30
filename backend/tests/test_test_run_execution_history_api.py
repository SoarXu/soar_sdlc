from uuid import uuid4

import pytest

from app.db.session import SessionLocal, engine
from app.models.test_case import TestCase as CaseModel
from app.models.test_run import TestRunCase as RunCaseModel


def _post(client, path, payload):
    response = client.post(f"/api/v1/{path}", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _case_and_run(client):
    client.enable_real_iteration_defaults()
    project = _post(client, "projects", {"name": f"Run history-{uuid4().hex[:8]}"})
    iteration = _post(client, "iterations", {"project_ids": [project["id"]], "name": "Run history iteration"})
    case = _post(client, "test-cases", {
        "project_id": project["id"], "iteration_id": iteration["id"], "title": "Run history case",
        "steps_content": "<p>Submit form</p>", "expected_result": "<p>Success</p>",
    })
    run = _post(client, "test-runs", {"project_id": project["id"], "name": "Regression run"})
    association = _post(client, f"test-runs/{run['id']}/cases", {"test_case_ids": [case["id"]]})[0]
    return project["id"], case["id"], run["id"], association["id"]


def _execute(client, association_id, result, time="2026-11-27T12:00:00", **extra):
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json={
        "result": result, "execute_time": time, "remark": "Execution remark <plain>", **extra,
    })
    assert response.status_code == 200, response.text
    return response.json()


def _history(client, case_id):
    response = client.get(f"/api/v1/test-cases/{case_id}/executions")
    assert response.status_code == 200, response.text
    return response.json()


def test_history_source_resolves_current_name_and_retains_deleted_run_name(client):
    _, case_id, run_id, association_id = _case_and_run(client)
    _execute(client, association_id, "failed", remark="Retained evidence")
    original = _history(client, case_id)[0]
    assert original["test_run_name"] == "Regression run"
    assert original["test_run_deleted"] is False
    renamed = client.patch(f"/api/v1/test-runs/{run_id}", json={"name": "Renamed regression run"})
    assert renamed.status_code == 200, renamed.text
    assert _history(client, case_id)[0]["test_run_name"] == "Renamed regression run"
    deleted = client.delete(f"/api/v1/test-runs/{run_id}")
    assert deleted.status_code in {200, 204}, deleted.text
    retained = _history(client, case_id)
    assert len(retained) == 1
    assert retained[0]["test_run_id"] == run_id
    assert retained[0]["test_run_name"] == "Renamed regression run"
    assert retained[0]["test_run_deleted"] is True
    assert retained[0]["steps_result_json"] == original["steps_result_json"]
    assert retained[0]["result"] == original["result"]


@pytest.mark.parametrize("unavailable", ["missing", "other_project"])
def test_history_source_handles_unavailable_run_without_exposing_other_project_name(client, unavailable):
    from app.models.test_case_execution import TestCaseExecutionLog
    from app.models.test_run import TestRun

    _, case_id, run_id, association_id = _case_and_run(client)
    _execute(client, association_id, "passed")
    history_id = _history(client, case_id)[0]["id"]
    with SessionLocal() as db:
        if unavailable == "missing":
            db.get(TestCaseExecutionLog, history_id).test_run_id = 9223372036854775806
        else:
            db.get(TestRun, run_id).project_id = -1
        db.commit()
    history = _history(client, case_id)
    assert len(history) == 1
    assert history[0]["test_run_name"] is None
    assert history[0]["test_run_deleted"] is True


def test_direct_history_has_no_test_run_source_name(client):
    _, case_id, _, _ = _case_and_run(client)
    _post(client, f"test-cases/{case_id}/executions", {
        "steps_result_json": [{"result": "passed"}],
    })
    history = _history(client, case_id)
    assert history[0]["test_run_id"] is None
    assert history[0]["test_run_name"] is None
    assert history[0]["test_run_deleted"] is False


@pytest.mark.parametrize("result", ["passed", "failed", "blocked", "ignored"])
def test_run_execution_is_in_case_history_and_bug_uses_it(client, result):
    project_id, case_id, run_id, association_id = _case_and_run(client)
    executed = _execute(client, association_id, result)
    history = _history(client, case_id)
    assert len(history) == 1
    log = history[0]
    assert log["result"] == result
    assert log["execute_time"] == executed["execute_time"]
    assert log["executor_id"] == executed["tester_id"]
    assert log["test_run_id"] == run_id
    assert log["test_run_case_id"] == association_id
    assert log["steps_result_json"][0]["actual"] == "Execution remark <plain>"
    assert log["steps_result_json"][0]["expected"] == "<p>Success</p>"
    assert log["steps_result_json"][0]["rich_content"] is True
    for path in [f"test-cases/{case_id}", "test-cases", f"projects/{project_id}/test-cases"]:
        data = client.get(f"/api/v1/{path}").json()
        if path == "test-cases":
            data = next(item for item in data if item["id"] == case_id)
        elif path.startswith("projects/"):
            data = data["items"][0]
        assert data["last_execute_result"] == result
    bug = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Bug from run execution"})
    assert bug.status_code == (200 if result in {"failed", "blocked"} else 400), bug.text
    if bug.status_code == 200:
        assert "Execution remark <plain>" == bug.json()["actual_result"]
        assert "Submit form" in bug.json()["reproduce_steps"]


def test_run_reexecution_appends_immutable_history_but_metadata_edit_does_not(client):
    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed", remark="First failure")
    updated = client.patch(f"/api/v1/test-run-cases/{association_id}", json={"remark": "Edited assignment remark"})
    assert updated.status_code == 200, updated.text
    assert len(_history(client, case_id)) == 1
    _execute(client, association_id, "failed", "2026-11-27T13:00:00", remark="Second failure")
    _execute(client, association_id, "passed", "2026-11-27T14:00:00", remark="Fixed")
    history = _history(client, case_id)
    assert [item["result"] for item in history] == ["passed", "failed", "failed"]
    assert [item["steps_result_json"][0]["actual"] for item in history] == ["Fixed", "Second failure", "First failure"]
    _execute(client, association_id, "not_run")
    assert len(_history(client, case_id)) == 3, "resetting assignment is not an execution"
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "passed"


def test_latest_summary_and_bug_follow_history_time_then_id_across_both_sources(client):
    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed", "2026-11-27T12:00:00")
    _execute(client, association_id, "passed", "2026-11-27T10:00:00")
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "failed"
    _post(client, f"test-cases/{case_id}/executions", {
        "execute_time": "2026-11-27T09:00:00", "steps_result_json": [{"result": "passed"}],
    })
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "failed"
    _post(client, f"test-cases/{case_id}/executions", {
        "execute_time": "2026-11-27T12:00:00", "steps_result_json": [{"result": "passed"}],
    })
    history = _history(client, case_id)
    assert history[0]["result"] == "passed"
    assert history[0]["test_run_id"] is None
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "passed"


@pytest.mark.parametrize("payload", [{"result": "invalid"}, {"result": "failed", "execute_time": None}])
def test_run_execution_validates_result_and_defaults_null_time(client, payload):
    _, case_id, _, association_id = _case_and_run(client)
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json=payload)
    assert response.status_code == (422 if payload["result"] == "invalid" else 200), response.text
    history = _history(client, case_id)
    assert len(history) == (0 if payload["result"] == "invalid" else 1)
    if history:
        assert history[0]["execute_time"]


def test_legacy_run_backfill_is_idempotent_and_keeps_direct_history(client):
    from app.db.test_run_history import backfill_test_run_execution_history

    _, case_id, run_id, association_id = _case_and_run(client)
    direct = _post(client, f"test-cases/{case_id}/executions", {
        "execute_time": "2026-11-27T10:00:00", "steps_result_json": [{"result": "failed", "actual": "Direct evidence"}],
    })
    with SessionLocal() as db:
        record = db.get(RunCaseModel, association_id)
        record.result = "passed"
        record.execute_time = "2026-11-27 12:00:00"
        record.remark = "Legacy run result"
        case = db.get(CaseModel, case_id)
        case.steps_content = None
        case.expected_result = None
        case.steps_json = [{"step": "Submit <legacy>", "expected": "Success <legacy>"}]
        db.commit()
    with engine.begin() as connection:
        backfill_test_run_execution_history(connection)
        backfill_test_run_execution_history(connection)
    history = _history(client, case_id)
    assert len(history) == 2
    assert history[0]["test_run_id"] == run_id
    assert history[0]["result"] == "passed"
    assert history[0]["steps_result_json"][0]["actual"] == "Legacy run result"
    assert history[0]["steps_result_json"][0]["step"] == "Submit &lt;legacy&gt;"
    assert history[0]["steps_result_json"][0]["expected"] == "Success &lt;legacy&gt;"
    assert history[1]["id"] == direct["id"]
    assert history[1]["steps_result_json"][0]["actual"] == "Direct evidence"
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "passed"


@pytest.mark.parametrize("source", ["case", "run"])
def test_latest_summary_uses_current_read_after_an_older_transaction_snapshot(client, source):
    from app.services.test_case_service import create_test_case_execution
    from app.services.test_run_service import update_test_run_case
    from app.views.test_case_view import TestCaseExecutionCreate
    from app.views.test_run_view import TestRunCaseUpdate

    _, case_id, _, association_id = _case_and_run(client)
    with SessionLocal() as older_transaction:
        # A permission check/initial lookup can establish an RR snapshot before another execution commits.
        older_transaction.query(CaseModel).filter(CaseModel.id == case_id).one()
        _execute(client, association_id, "failed", "2026-11-27T14:00:00")
        if source == "case":
            create_test_case_execution(older_transaction, case_id, TestCaseExecutionCreate(
                execute_time="2026-11-27T12:00:00", steps_result_json=[{"result": "passed"}],
            ))
        else:
            update_test_run_case(older_transaction, association_id, TestRunCaseUpdate(
                result="passed", execute_time="2026-11-27T12:00:00",
            ))
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "failed"
    assert _history(client, case_id)[0]["result"] == "failed"


@pytest.mark.parametrize("unavailable", ["deleted", "moved"])
def test_run_execution_cannot_log_against_an_unavailable_case(client, unavailable):
    _, case_id, _, association_id = _case_and_run(client)
    with SessionLocal() as db:
        case = db.get(CaseModel, case_id)
        if unavailable == "deleted":
            case.deleted = 1
        else:
            case.project_id = -1
        db.commit()
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json={"result": "failed"})
    assert response.status_code == (404 if unavailable == "deleted" else 400), response.text
    with SessionLocal() as db:
        assert db.get(RunCaseModel, association_id).result == "not_run", "failed writes must roll back"


def test_execution_history_requires_project_view_permission(client):
    from app.core.security import create_access_token
    from app.models.user import User

    _, case_id, _, association_id = _case_and_run(client)
    _execute(client, association_id, "failed")
    with SessionLocal() as db:
        outsider = User(username=f"history-outsider-{uuid4().hex[:8]}", full_name="Outsider", password_hash="unused", is_active=True)
        db.add(outsider)
        db.commit()
        token = create_access_token(outsider.username)
    path = f"/api/v1/test-cases/{case_id}/executions"
    assert client.get(path, headers={"X-Test-No-Auth": "1"}).status_code == 401
    assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get(path).status_code == 200


def test_runtime_upgrade_from_legacy_columns_then_migration_is_idempotent(client):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text

    from app.db.schema import ensure_runtime_schema

    assert engine.url.database.endswith("_test"), "schema regression runs only in the isolated test database"
    _, case_id, _, association_id = _case_and_run(client)
    with SessionLocal() as db:
        record = db.get(RunCaseModel, association_id)
        record.result = "failed"
        record.execute_time = "2026-11-27 12:00:00"
        record.remark = "Legacy startup"
        db.commit()
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE test_case_execution_log DROP INDEX ix_test_case_execution_log_test_run_case_id"))
        connection.execute(text("ALTER TABLE test_case_execution_log DROP INDEX ix_test_case_execution_log_case_time"))
        connection.execute(text("ALTER TABLE test_case_execution_log DROP COLUMN test_run_case_id, DROP COLUMN test_run_id"))
        connection.execute(text("ALTER TABLE test_cases DROP COLUMN steps_content"))
    ensure_runtime_schema(engine)
    ensure_runtime_schema(engine)
    migration_path = Path(__file__).parents[1] / "alembic/versions/20261127_002_test_run_execution_history.py"
    spec = importlib.util.spec_from_file_location("run_history_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
    history = _history(client, case_id)
    assert len(history) == 1
    assert history[0]["result"] == "failed"
    assert history[0]["test_run_case_id"] == association_id
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == "failed"


def test_concurrent_backfills_and_older_snapshot_do_not_duplicate_run_history(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import text

    from app.db.test_run_history import backfill_test_run_execution_history

    _, case_id, _, association_id = _case_and_run(client)
    with SessionLocal() as db:
        record = db.get(RunCaseModel, association_id)
        record.result = "blocked"
        record.execute_time = "2026-11-27 12:00:00"
        db.commit()
    barrier = Barrier(2)

    def recover():
        with engine.begin() as connection:
            # Explicitly establish the old snapshot before either worker imports.
            connection.execute(text("SELECT COUNT(*) FROM test_case_execution_log")).scalar()
            barrier.wait(timeout=10)
            backfill_test_run_execution_history(connection)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = [workers.submit(recover) for _ in range(2)]
        for result in results:
            result.result(timeout=20)
    history = _history(client, case_id)
    assert len(history) == 1
    assert history[0]["test_run_case_id"] == association_id


@pytest.mark.parametrize("results, expected", [
    (["passed", "failed"], "failed"),
    (["blocked", "failed"], "failed"),
    (["passed", "blocked"], "blocked"),
    (["ignored", "ignored"], "ignored"),
    (["ignored", "passed"], "passed"),
])
def test_detailed_run_execution_preserves_steps_screenshots_and_aggregates_result(client, results, expected):
    _, case_id, run_id, association_id = _case_and_run(client)
    screenshot = '<p>按钮未出现</p><img src="data:image/png;base64,' + 'A' * 90000 + '">'
    steps = [{"step": f"Step {index}", "expected": f"Expected {index}", "result": result,
              "actual": "按钮未出现" if index == 0 else "", "actual_html": screenshot if index == 0 else "",
              "rich_content": False} for index, result in enumerate(results)]
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json={
        "execute_time": "2026-11-27T18:00:00", "steps_result_json": steps,
        "result": "passed",  # The server derives the actual overall result from steps.
    })
    assert response.status_code == 200, response.text
    assert response.json()["result"] == expected
    assert "按钮未出现" in response.json()["remark"]
    history = _history(client, case_id)
    assert len(history) == 1, "one case save creates one log, not one log per step"
    assert history[0]["result"] == expected
    assert history[0]["steps_result_json"] == steps
    assert history[0]["test_run_id"] == run_id
    assert client.get(f"/api/v1/test-cases/{case_id}").json()["last_execute_result"] == expected
    if expected in {"failed", "blocked"}:
        bug = client.post(f"/api/v1/test-cases/{case_id}/bugs", json={"title": "Detailed run screenshot bug"})
        assert bug.status_code == 200, bug.text
        assert screenshot in bug.json()["actual_result"]


@pytest.mark.parametrize("steps", [[], [{"result": "not_run"}], [{"result": "invalid"}], [{}], [{"result": {}}], [{"result": []}]])
def test_detailed_run_execution_rejects_invalid_step_results_without_writing(client, steps):
    _, case_id, _, association_id = _case_and_run(client)
    response = client.patch(f"/api/v1/test-run-cases/{association_id}", json={"steps_result_json": steps})
    assert response.status_code == 422, response.text
    assert _history(client, case_id) == []
