"""Restore Bug reopen counts omitted by return_reopen transitions.

Revision ID: 20261130_001
Revises: 20261127_002
"""
from alembic import op
import sqlalchemy as sa

revision = "20261130_001"
down_revision = "20261127_002"
branch_labels = None
depends_on = None


def _backfill_bug_reopen_counts(connection) -> None:
    bugs = sa.table("bugs", sa.column("id", sa.BigInteger), sa.column("reopen_count", sa.Integer))
    logs = sa.table(
        "status_operation_log",
        sa.column("id", sa.BigInteger), sa.column("object_type", sa.String),
        sa.column("object_id", sa.BigInteger), sa.column("action", sa.String),
        sa.column("operation_kind", sa.String), sa.column("selected_values", sa.JSON),
        sa.column("create_time", sa.DateTime),
    )
    affected_ids = sa.select(logs.c.object_id).where(
        logs.c.object_type == "bug", logs.c.operation_kind == "state", logs.c.action == "return_reopen",
    )
    affected_bugs = connection.execute(
        sa.select(bugs).where(bugs.c.id.in_(affected_ids)).with_for_update()
    ).mappings().all()
    for bug in affected_bugs:
        events = connection.execute(sa.select(logs).where(
            logs.c.object_type == "bug", logs.c.object_id == bug["id"],
            logs.c.operation_kind == "state",
            logs.c.action.in_(("activate", "verification_failed", "return_reopen")),
        ).order_by(logs.c.create_time, logs.c.id)).mappings().all()
        # Retain older counts whose supporting logs might predate this audit table.
        if (bug["reopen_count"] or 0) < len(events):
            connection.execute(bugs.update().where(bugs.c.id == bug["id"]).values(reopen_count=len(events)))
        for count, event in enumerate(events, start=1):
            selected = event["selected_values"]
            if event["action"] != "activate" or not isinstance(selected, dict):
                continue
            recorded_count = selected.get("reopen_count_after")
            if not isinstance(recorded_count, int) or recorded_count >= count:
                continue
            connection.execute(logs.update().where(logs.c.id == event["id"]).values(selected_values={
                **selected, "reopen_count_before": count - 1, "reopen_count_after": count,
            }))


def upgrade() -> None:
    _backfill_bug_reopen_counts(op.get_bind())


def downgrade() -> None:
    # Keep corrected counters and audit records; reverting would restore lost counts.
    pass
