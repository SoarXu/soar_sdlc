"""Keep Git parent order and commit/merge identities for the history view."""
from alembic import op
import sqlalchemy as sa


revision = "20261223_001"
down_revision = "20261222_001"
branch_labels = None
depends_on = None

_COLUMNS = {"committer_name": sa.String(150), "parent_shas": sa.JSON(), "merge_info": sa.JSON()}


def _existing():
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns("devops_commits")}


def upgrade():
    existing = set() if op.get_context().as_sql else _existing()
    for name, kind in _COLUMNS.items():
        if name not in existing:
            op.add_column("devops_commits", sa.Column(name, kind, nullable=True))


def downgrade():
    existing = _COLUMNS if op.get_context().as_sql else _existing()
    for name in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("devops_commits", name)
