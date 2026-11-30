import json

from sqlalchemy import text

from app.core.test_case_execution import test_run_execution_steps


def backfill_test_run_execution_history(connection) -> None:
    """Recover only the last saved legacy run snapshot; prior overwritten results are unknown."""
    rows = connection.execute(text("""
        SELECT c.id AS test_case_id, r.id AS test_run_id, rc.id AS test_run_case_id,
            rc.tester_id AS executor_id, rc.execute_time, rc.result, rc.remark,
            c.steps_content, c.steps_json, c.expected_result
        FROM test_run_cases rc
        JOIN test_runs r ON r.id = rc.test_run_id AND r.deleted = 0
        JOIN test_cases c ON c.id = rc.test_case_id AND c.deleted = 0 AND c.project_id = r.project_id
        WHERE rc.execute_time IS NOT NULL AND rc.result IN ('passed', 'failed', 'blocked', 'ignored')
        ORDER BY rc.id
        FOR UPDATE
    """)).mappings().all()
    # Lock the run snapshots until the caller commits, then check source IDs with
    # a current read. Concurrent startups cannot both import the same snapshot,
    # even if a caller established an older REPEATABLE READ snapshot beforehand.
    existing_sources = set(connection.execute(text("""
        SELECT test_run_case_id FROM test_case_execution_log
        WHERE test_run_case_id IS NOT NULL FOR UPDATE
    """)).scalars())
    snapshots = []
    for row in sorted(rows, key=lambda row: (row["execute_time"], row["test_run_case_id"])):
        if row["test_run_case_id"] in existing_sources:
            continue
        steps_json = json.loads(row["steps_json"]) if isinstance(row["steps_json"], str) else row["steps_json"]
        snapshot = {key: row[key] for key in ("test_case_id", "test_run_id", "test_run_case_id", "executor_id", "execute_time", "result")}
        snapshot["steps_result_json"] = json.dumps(test_run_execution_steps(
            row["steps_content"], steps_json, row["expected_result"], row["result"], row["remark"],
        ), ensure_ascii=False)
        snapshots.append(snapshot)
    if snapshots:
        connection.execute(text("""
            INSERT INTO test_case_execution_log
                (test_case_id, test_run_id, test_run_case_id, executor_id, execute_time, result, steps_result_json)
            VALUES (:test_case_id, :test_run_id, :test_run_case_id, :executor_id, :execute_time, :result, :steps_result_json)
        """), snapshots)
    connection.execute(text("""
        UPDATE test_cases c
        JOIN test_case_execution_log latest ON latest.id = (
            SELECT history.id FROM test_case_execution_log history
            WHERE history.test_case_id = c.id ORDER BY history.execute_time DESC, history.id DESC LIMIT 1
        )
        SET c.last_execute_time = latest.execute_time, c.last_execute_result = latest.result
        WHERE c.deleted = 0 AND EXISTS (
            SELECT 1 FROM test_case_execution_log source
            WHERE source.test_case_id = c.id AND source.test_run_case_id IS NOT NULL
        )
    """))
