"""Expand Bug result fields to preserve screenshot evidence.

Revision ID: 20261127_001
Revises: 20261113_001
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "20261127_001"
down_revision = "20261113_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name not in {"mysql", "mariadb"}:
        return
    offline = context.is_offline_mode()
    columns = {} if offline else {column["name"]: column for column in sa.inspect(bind).get_columns("bugs")}
    for name in ("reproduce_steps", "expected_result", "actual_result"):
        if offline or (name in columns and columns[name]["type"].__class__.__name__.upper() in {"TEXT", "TINYTEXT"}):
            op.alter_column("bugs", name, existing_type=sa.Text(), type_=mysql.MEDIUMTEXT(), existing_nullable=True)


def downgrade() -> None:
    # Retain capacity so existing screenshots cannot be truncated by a downgrade.
    pass
