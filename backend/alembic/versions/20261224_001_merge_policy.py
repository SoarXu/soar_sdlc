"""Keep existing repository requirements during upgrade."""
from alembic import op
import sqlalchemy as sa

revision = "20261224_001"
down_revision = "20261223_003"
branch_labels = None
depends_on = None
TABLE = "devops_repository_links"
FLAGS = ("require_work_item", "require_code_review", "require_build")


def upgrade():
    columns = set() if op.get_context().as_sql else {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    for flag in FLAGS:
        if flag not in columns:
            op.add_column(TABLE, sa.Column(flag, sa.Boolean(), nullable=False, server_default=sa.text("1")))


def downgrade():
    for flag in reversed(FLAGS):
        op.drop_column(TABLE, flag)
