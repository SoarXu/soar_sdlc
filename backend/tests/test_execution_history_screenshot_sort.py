from datetime import datetime, timedelta

from sqlalchemy import text

from app.db.session import SessionLocal
from app.models.test_case_execution import TestCaseExecutionLog
from app.services.test_case_service import list_test_case_executions
from test_test_run_execution_history_api import _case_and_run


def test_screenshot_history_does_not_exhaust_mysql_sort_buffer(client):
    _, case_id, run_id, association_id = _case_and_run(client)
    image = '<img src="data:image/png;base64,' + 'A' * 600000 + '">'
    with SessionLocal() as db:
        executions = []
        for index, minute in enumerate([3, 1, 3, 2]):
            execution = TestCaseExecutionLog(
                test_case_id=case_id, test_run_id=run_id, test_run_case_id=association_id,
                execute_time=datetime(2026, 12, 1, 12) + timedelta(minutes=minute),
                result="failed", steps_result_json=[{"result": "failed", "actual_html": image}],
            )
            db.add(execution)
            executions.append(execution)
        db.commit()
        expected = sorted(executions, key=lambda row: (row.execute_time, row.id), reverse=True)
        expected_ids = [row.id for row in expected]
        original_buffer = db.execute(text("SELECT @@SESSION.sort_buffer_size")).scalar_one()
        try:
            db.execute(text("SET SESSION sort_buffer_size = 32768"))
            rows = list_test_case_executions(db, case_id)
            assert [row.id for row in rows] == expected_ids
            assert all(row.test_run_name == "Regression run" for row in rows)
            assert all(row.steps_result_json[0]["actual_html"] == image for row in rows)
        finally:
            db.execute(text(f"SET SESSION sort_buffer_size = {int(original_buffer)}"))
