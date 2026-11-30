"""Include test-run execution snapshots in test-case history.

Revision ID: 20261127_002
Revises: 20261127_001
"""
from alembic import op
import sqlalchemy as sa

from app.db.test_run_history import backfill_test_run_execution_history

revision = "20261127_002"
down_revision = "20261127_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    offline = op.get_context().as_sql
    columns = set() if offline else {column["name"] for column in sa.inspect(bind).get_columns("test_case_execution_log")}
    for name in ("test_run_id", "test_run_case_id"):
        if name not in columns:
            op.add_column("test_case_execution_log", sa.Column(name, sa.BigInteger(), nullable=True))
    indexes = set() if offline else {index["name"] for index in sa.inspect(bind).get_indexes("test_case_execution_log")}
    if "ix_test_case_execution_log_test_run_case_id" not in indexes:
        op.create_index("ix_test_case_execution_log_test_run_case_id", "test_case_execution_log", ["test_run_case_id"])
    if "ix_test_case_execution_log_case_time" not in indexes:
        op.create_index("ix_test_case_execution_log_case_time", "test_case_execution_log", ["test_case_id", "execute_time", "id"])
    if not offline and bind.dialect.name in {"mysql", "mariadb"}:
        backfill_test_run_execution_history(bind)


def downgrade() -> None:
    # Preserve execution snapshots and their source when rolling application code back.
    pass
