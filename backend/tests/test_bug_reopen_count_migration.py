import importlib.util
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import sqlalchemy as sa

from app.services.exception_center_service import _bug_activation_audit_is_inconsistent_from_context


def _migration_module():
    path = Path(__file__).parents[1] / "alembic/versions/20261130_001_backfill_bug_reopen_counts.py"
    assert path.exists(), "Bug reopen count backfill migration must exist"
    spec = importlib.util.spec_from_file_location("backfill_bug_reopen_counts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_backfill_restores_missing_returns_without_double_counting_or_reducing_counts():
    migration = _migration_module()
    engine = sa.create_engine("sqlite:///:memory:")
    metadata = sa.MetaData()
    bugs = sa.Table("bugs", metadata, sa.Column("id", sa.Integer, primary_key=True), sa.Column("reopen_count", sa.Integer))
    logs = sa.Table(
        "status_operation_log", metadata,
        sa.Column("id", sa.Integer, primary_key=True), sa.Column("object_type", sa.String),
        sa.Column("object_id", sa.Integer), sa.Column("action", sa.String),
        sa.Column("operation_kind", sa.String), sa.Column("selected_values", sa.JSON),
        sa.Column("create_time", sa.DateTime),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(bugs.insert(), [
            {"id": 1, "reopen_count": 2}, {"id": 2, "reopen_count": 7},
            {"id": 3, "reopen_count": 0}, {"id": 4, "reopen_count": 1},
        ])
        events = [
            (1, 1, "bug", "return_reopen", "state", None),
            (2, 1, "bug", "verification_failed", "state", None),
            (3, 1, "bug", "activate", "state", {"reopen_count_before": 1, "reopen_count_after": 2, "reopen_reason": "Keep me"}),
            (4, 1, "bug", "return_reopen", "state", None),
            (5, 2, "bug", "return_reopen", "state", None),
            (6, 3, "task", "return_reopen", "state", None),
            (7, 3, "bug", "return_reopen", "comment", None),
            (8, 4, "bug", "verification_failed", "state", None),
        ]
        connection.execute(logs.insert(), [
            dict(zip(("id", "object_id", "object_type", "action", "operation_kind", "selected_values"), event), create_time=datetime(2026, 11, 30))
            for event in events
        ])
        migration._backfill_bug_reopen_counts(connection)
        migration._backfill_bug_reopen_counts(connection)
        assert dict(connection.execute(sa.select(bugs.c.id, bugs.c.reopen_count)).all()) == {1: 4, 2: 7, 3: 0, 4: 1}
        assert connection.scalar(sa.select(logs.c.selected_values).where(logs.c.id == 3)) == {
            "reopen_count_before": 2, "reopen_count_after": 3, "reopen_reason": "Keep me",
        }
        assert connection.scalar(sa.select(sa.func.count()).select_from(logs)) == len(events)


def test_activation_audit_counts_return_reopen_before_activation():
    now = datetime(2026, 11, 30)
    operations = [
        SimpleNamespace(id=1, operation_kind="state", action="return_reopen", create_time=now),
        SimpleNamespace(id=2, operation_kind="state", action="verification_failed", create_time=now),
        SimpleNamespace(id=3, operation_kind="state", action="activate", create_time=now, reason="Reproduced", actor_id=1,
                        selected_values={"reopen_reason": "Reproduced", "reopen_count_after": 3}),
        SimpleNamespace(id=4, operation_kind="state", action="return_reopen", create_time=now),
    ]
    histories = [
        SimpleNamespace(operation_log_id=3, leave_reason="reactivated", left_at=now, enter_reason="created"),
        SimpleNamespace(operation_log_id=3, leave_reason=None, left_at=None, enter_reason="reactivated"),
    ]
    context = SimpleNamespace(operations={("bug", 1): operations}, histories={("bug", 1): histories})
    assert not _bug_activation_audit_is_inconsistent_from_context(context, SimpleNamespace(id=1, reopen_count=4))
    assert _bug_activation_audit_is_inconsistent_from_context(context, SimpleNamespace(id=1, reopen_count=3))


def test_backfill_updates_mysql_counter_and_activation_audit(client):
    from app.db.session import SessionLocal
    from app.models.bug import Bug
    from app.models.status_operation import StatusOperationLog

    migration = _migration_module()
    project = client.post("/api/v1/projects", json={"name": "Reopen count migration"}).json()
    created = client.post("/api/v1/bugs", json={"project_id": project["id"], "title": "Legacy reopen count"})
    assert created.status_code == 200, created.text
    bug = created.json()
    now = datetime(2026, 11, 30)
    with SessionLocal() as db:
        db.add(StatusOperationLog(
            object_type="bug", object_id=bug["id"], action="return_reopen", operation_kind="state",
            to_status="Fixing", effective_time=now, create_time=now,
        ))
        db.flush()
        activation = StatusOperationLog(
            object_type="bug", object_id=bug["id"], action="activate", operation_kind="state",
            to_status="Fixing", effective_time=now, create_time=now,
            selected_values={"reopen_count_before": 0, "reopen_count_after": 1, "reopen_reason": "Preserved"},
        )
        db.add(activation)
        db.flush()
        row = db.query(Bug).filter(Bug.id == bug["id"]).one()
        row.reopen_count = 1
        db.flush()
        migration._backfill_bug_reopen_counts(db.connection())
        migration._backfill_bug_reopen_counts(db.connection())
        db.refresh(row)
        db.refresh(activation)
        assert row.reopen_count == 2
        assert row.current_state_id == bug["current_state_id"]
        assert activation.selected_values == {
            "reopen_count_before": 1, "reopen_count_after": 2, "reopen_reason": "Preserved",
        }
