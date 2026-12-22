"""Track verified Gitea merge results independently of review decisions."""

from alembic import op
import sqlalchemy as sa


revision = "20261222_001"
down_revision = "20261215_001"
branch_labels = None
depends_on = None


def _has_column():
    return any(column["name"] == "is_merge_only"
               for column in sa.inspect(op.get_bind()).get_columns("devops_commits"))


def upgrade():
    if op.get_context().as_sql or not _has_column():
        op.add_column("devops_commits", sa.Column("is_merge_only", sa.Boolean(), nullable=False,
                                                  server_default=sa.text("0")))


def downgrade():
    if op.get_context().as_sql or _has_column():
        op.drop_column("devops_commits", "is_merge_only")
