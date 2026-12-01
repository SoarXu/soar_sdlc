"""Record actual test-run start and completion times.

Revision ID: 20261201_001
Revises: 20261130_001
"""
from alembic import op
import sqlalchemy as sa

from app.db.test_run_actual_times import backfill_test_run_actual_times

revision = "20261201_001"
down_revision = "20261130_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    offline = op.get_context().as_sql
    columns = set() if offline else {column["name"] for column in sa.inspect(bind).get_columns("test_runs")}
    for name in ("actual_started_at", "actual_completed_at"):
        if name not in columns:
            op.add_column("test_runs", sa.Column(name, sa.DateTime(), nullable=True))
    if not offline:
        backfill_test_run_actual_times(bind)


def downgrade() -> None:
    # Retain actual execution times when rolling application code back.
    pass
