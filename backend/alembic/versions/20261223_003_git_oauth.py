"""Gitea OAuth clients and short-lived authorization attempts."""
from alembic import op
import sqlalchemy as sa

revision = "20261223_003"
down_revision = "20261223_002"
branch_labels = None
depends_on = None


def upgrade():
    tables = set() if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())
    if "devops_git_oauth_configs" not in tables:
        op.create_table("devops_git_oauth_configs",
                        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
                        sa.Column("client_id", sa.String(255), nullable=False),
                        sa.Column("secret_encrypted", sa.Text(), nullable=False),
                        sa.Column("redirect_uri", sa.String(600), nullable=False),
                        sa.Column("scope", sa.String(255), nullable=False))
    if "devops_git_oauth_states" not in tables:
        op.create_table("devops_git_oauth_states",
                        sa.Column("id", sa.BigInteger(), primary_key=True),
                        sa.Column("connection_id", sa.BigInteger(), nullable=False),
                        sa.Column("user_id", sa.BigInteger(), nullable=False),
                        sa.Column("state_hash", sa.String(64), unique=True, nullable=False),
                        sa.Column("verifier", sa.Text(), nullable=False),
                        sa.Column("expires", sa.BigInteger(), nullable=False))


def downgrade():
    op.drop_table("devops_git_oauth_states")
    op.drop_table("devops_git_oauth_configs")
