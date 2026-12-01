import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.models.audit_log import AuditLog
from app.models.test_run import TestRun as RunModel
from test_test_run_lifecycle_api import _setup, _detail, _execute, _post


@pytest.mark.parametrize("state,actions,has_end", [
    ("planning", [], False),
    ("running", ["start"], False),
    ("finished", ["start", "complete"], True),
    ("running", ["start", "complete", "reopen"], False),
    ("finished", ["start", "complete", "reopen", "complete"], True),
    ("finished", [], False),
])
def test_backfill_only_uses_known_events_and_is_idempotent(client, state, actions, has_end):
    from app.db.test_run_actual_times import backfill_test_run_actual_times

    run, _, _ = _setup(client, 0)
    times = [datetime(2026, 11, 29, 10, i) for i in range(len(actions))]
    with SessionLocal() as db:
        db.get(RunModel, run["id"]).status = state
        for action, time in zip(actions, times):
            db.add(AuditLog(object_type="test_run", object_id=run["id"], action=action, create_time=time))
        db.commit()
    with engine.begin() as connection:
        backfill_test_run_actual_times(connection)
        backfill_test_run_actual_times(connection)
    detail = _detail(client, run)
    assert detail["actual_started_at"] == (times[0].isoformat() if actions else None)
    assert detail["actual_completed_at"] == (times[-1].isoformat() if has_end else None)
    if actions:
        # A later known timestamp is not overwritten on subsequent startup.
        with SessionLocal() as db:
            db.get(RunModel, run["id"]).actual_started_at = datetime(2026, 11, 28)
            db.commit()
        with engine.begin() as connection:
            backfill_test_run_actual_times(connection)
        assert _detail(client, run)["actual_started_at"] == "2026-11-28T00:00:00"


@pytest.mark.parametrize("first", ["runtime", "alembic"])
def test_existing_database_upgrade_and_repeat_startup_preserve_times(client, first):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from app.db.schema import ensure_runtime_schema

    assert engine.url.database.endswith("_test")
    run, _, selected = _setup(client, 1)
    _execute(client, selected[0])
    _post(client, f"test-runs/{run['id']}/complete", {})
    history = _detail(client, run)["lifecycle_history"]
    spec = importlib.util.spec_from_file_location("actual_times_migration", Path(__file__).parents[1] / "alembic/versions/20261201_001_test_run_actual_times.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE test_runs DROP COLUMN actual_started_at, DROP COLUMN actual_completed_at"))

    def upgrade():
        with engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()

    try:
        if first == "runtime":
            ensure_runtime_schema(engine)
            upgrade()
        else:
            upgrade()
            ensure_runtime_schema(engine)
        ensure_runtime_schema(engine)
        upgrade()
        detail = _detail(client, run)
        assert detail["actual_started_at"] == history[-1]["create_time"]
        assert detail["actual_completed_at"] == history[0]["create_time"]
        _post(client, f"test-runs/{run['id']}/reopen", {})
        ensure_runtime_schema(engine)
        assert _detail(client, run)["actual_completed_at"] is None
    finally:
        ensure_runtime_schema(engine)
