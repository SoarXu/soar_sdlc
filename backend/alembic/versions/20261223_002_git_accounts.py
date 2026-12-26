"""Personal Git credentials scoped to a user and platform."""
from alembic import op
import sqlalchemy as sa

revision = "20261223_002"
down_revision = "20261223_001"
branch_labels = None
depends_on = None


def upgrade():
    if not op.get_context().as_sql and sa.inspect(op.get_bind()).has_table("devops_git_accounts"):
        return
    op.create_table("devops_git_accounts",
                    sa.Column("id", sa.BigInteger(), primary_key=True),
                    sa.Column("user_id", sa.BigInteger(), nullable=False),
                    sa.Column("connection_id", sa.BigInteger(), nullable=False),
                    sa.UniqueConstraint("user_id", "connection_id", name="uk_git_account_user_platform"),
                    sa.Column("username", sa.String(255), nullable=False),
                    sa.Column("token_encrypted", sa.Text(), nullable=False),
                    sa.Column("verified", sa.Boolean(), nullable=False))


def downgrade():
    op.drop_table("devops_git_accounts")
