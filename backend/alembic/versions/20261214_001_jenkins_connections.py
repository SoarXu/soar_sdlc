"""Add Jenkins connections, job bindings and durable queue tracking."""

from alembic import op
import sqlalchemy as sa


revision = "20261214_001"
down_revision = "20261201_001"
branch_labels = None
depends_on = None


def upgrade():
    tables = set() if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())
    if "devops_jenkins_connections" not in tables:
        op.create_table(
            "devops_jenkins_connections",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("name", sa.String(150), nullable=False, unique=True),
            sa.Column("base_url", sa.String(600), nullable=False),
            sa.Column("username", sa.String(150), nullable=False),
            sa.Column("api_token_encrypted", sa.Text(), nullable=False),
            sa.Column("enabled", sa.Integer(), nullable=False),
            sa.Column("connection_status", sa.String(32), nullable=False),
            sa.Column("version", sa.String(64)),
            sa.Column("last_verified_at", sa.DateTime()),
            sa.Column("last_error", sa.String(500)),
        )
    if "devops_jenkins_bindings" not in tables:
        op.create_table(
            "devops_jenkins_bindings",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("job_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("connection_id", sa.BigInteger(), nullable=False),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("trigger_mode", sa.String(32), nullable=False),
            sa.Column("webhook_token_encrypted", sa.Text()),
            sa.Column("last_synced_at", sa.DateTime()),
            sa.Column("last_error", sa.String(500)),
        )
        op.create_index("ix_devops_jenkins_bindings_connection_id", "devops_jenkins_bindings", ["connection_id"])
    if "devops_jenkins_runs" not in tables:
        op.create_table(
            "devops_jenkins_runs",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("job_id", sa.BigInteger(), nullable=False),
            sa.Column("commit_id", sa.BigInteger()),
            sa.Column("branch_name", sa.String(255)),
            sa.Column("dedupe_key", sa.String(100), unique=True),
            sa.Column("trigger_mode", sa.String(32), nullable=False),
            sa.Column("trigger_user", sa.String(150), nullable=False),
            sa.Column("queue_id", sa.BigInteger()),
            sa.Column("build_number", sa.String(64)),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("last_error", sa.String(500)),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_jenkins_runs_job_status", "devops_jenkins_runs", ["job_id", "status"])


def downgrade():
    for name in ("devops_jenkins_runs", "devops_jenkins_bindings", "devops_jenkins_connections"):
        op.drop_table(name)
