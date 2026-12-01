"""Recover actual run times from lifecycle audits without fabricating unknown times."""

import sqlalchemy as sa


def backfill_test_run_actual_times(connection) -> None:
    runs = sa.table(
        "test_runs", sa.column("id", sa.BigInteger), sa.column("status", sa.String),
        sa.column("actual_started_at", sa.DateTime), sa.column("actual_completed_at", sa.DateTime),
    )
    logs = sa.table(
        "audit_log", sa.column("id", sa.BigInteger), sa.column("object_type", sa.String),
        sa.column("object_id", sa.BigInteger), sa.column("action", sa.String), sa.column("create_time", sa.DateTime),
    )
    # Current reads under the same parent locks used by execution/complete/reopen
    # prevent a concurrent startup from restoring a just-cleared completion time.
    candidates = connection.execute(sa.select(runs).where(sa.or_(
        runs.c.actual_started_at.is_(None),
        sa.and_(runs.c.status == "finished", runs.c.actual_completed_at.is_(None)),
    )).order_by(runs.c.id).with_for_update()).mappings().all()
    for run in candidates:
        events = connection.execute(sa.select(logs).where(
            logs.c.object_type == "test_run", logs.c.object_id == run["id"],
            logs.c.action.in_(("start", "complete", "reopen")),
        ).order_by(logs.c.id).with_for_update()).mappings().all()
        values = {}
        if run["actual_started_at"] is None:
            start = next((event for event in events if event["action"] == "start"), None)
            if start:
                values["actual_started_at"] = start["create_time"]
        if run["status"] == "finished" and run["actual_completed_at"] is None and events and events[-1]["action"] == "complete":
            values["actual_completed_at"] = events[-1]["create_time"]
        if values:
            connection.execute(runs.update().where(runs.c.id == run["id"]).values(**values))
