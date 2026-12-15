"""Add project-bound repositories, gated delivery and deployment history."""

from alembic import op
import sqlalchemy as sa


revision = "20261215_001"
down_revision = "20261214_001"
branch_labels = None
depends_on = None


def upgrade():
    tables = set() if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())
    if "devops_repository_links" not in tables:
        op.create_table(
            "devops_repository_links",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("repository_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("connection_id", sa.BigInteger(), nullable=False),
            sa.Column("remote_id", sa.BigInteger(), nullable=False),
            sa.Column("full_name", sa.String(length=150), nullable=False),
            sa.Column("secret_encrypted", sa.Text(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("hook_id", sa.BigInteger()),
            sa.Column("callback_base_url", sa.String(length=600)),
            sa.Column("last_event_at", sa.DateTime()),
            sa.Column("last_sync_at", sa.DateTime()),
            sa.Column("created_by", sa.BigInteger(), nullable=False),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("connection_id", "remote_id", name="uk_repository_link_source"),
        )
        op.create_index("ix_devops_repository_links_project_id", "devops_repository_links", ["project_id"])
    if "devops_repository_events" not in tables:
        op.create_table(
            "devops_repository_events",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("repository_id", sa.BigInteger(), nullable=False),
            sa.Column("delivery_key", sa.String(length=64), nullable=False),
            sa.Column("event", sa.String(length=32), nullable=False),
            sa.Column("accepted", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("payload", sa.JSON()),
            sa.Column("last_error", sa.String(length=500)),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("repository_id", "delivery_key", name="uk_repository_event"),
        )
        op.create_index("ix_devops_repository_events_status", "devops_repository_events", ["status"])
    if "devops_delivery_actions" not in tables:
        op.create_table(
            "devops_delivery_actions",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("repository_id", sa.BigInteger()),
            sa.Column("actor_id", sa.BigInteger()),
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column("details", sa.JSON(), nullable=False),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_devops_delivery_actions_project_id", "devops_delivery_actions", ["project_id"])
    if "devops_repository_pipelines" not in tables:
        op.create_table(
            "devops_repository_pipelines",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("repository_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("target_branch", sa.String(length=255), nullable=False),
            sa.Column("verify_job_id", sa.BigInteger()),
            sa.Column("package_job_id", sa.BigInteger()),
            sa.Column("publish_status", sa.Boolean(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
        )
    if "devops_repository_pulls" not in tables:
        op.create_table(
            "devops_repository_pulls",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("repository_id", sa.BigInteger(), nullable=False),
            sa.Column("number", sa.BigInteger(), nullable=False),
            sa.Column("title", sa.String(length=500), nullable=False),
            sa.Column("state", sa.String(length=32), nullable=False),
            sa.Column("head_branch", sa.String(length=255), nullable=False),
            sa.Column("target_branch", sa.String(length=255), nullable=False),
            sa.Column("head_sha", sa.String(length=64), nullable=False),
            sa.Column("merge_sha", sa.String(length=64)),
            sa.Column("commit_ids", sa.JSON(), nullable=False),
            sa.Column("links", sa.JSON(), nullable=False),
            sa.Column("mergeable", sa.Boolean(), nullable=False),
            sa.Column("review_floor", sa.BigInteger(), nullable=False),
            sa.Column("published", sa.String(length=100)),
            sa.Column("last_error", sa.String(length=500)),
            sa.Column("verify_run_id", sa.BigInteger()),
            sa.Column("package_run_id", sa.BigInteger()),
            sa.Column("synced_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("repository_id", "number", name="uk_repository_pull"),
        )
    if "devops_delivery_environments" not in tables:
        op.create_table(
            "devops_delivery_environments",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("repository_id", sa.BigInteger(), nullable=False),
            sa.Column("job_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("current_deployment_id", sa.BigInteger()),
            sa.Column("pending_deployment_id", sa.BigInteger()),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("project_id", "name", name="uk_delivery_env_name"),
        )
    if "devops_delivery_releases" not in tables:
        op.create_table(
            "devops_delivery_releases",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("repository_id", sa.BigInteger(), nullable=False),
            sa.Column("iteration_id", sa.BigInteger()),
            sa.Column("component_id", sa.BigInteger()),
            sa.Column("component_name", sa.String(length=150)),
            sa.Column("build_id", sa.BigInteger(), nullable=False),
            sa.Column("commit_id", sa.BigInteger(), nullable=False),
            sa.Column("commit_sha", sa.String(length=64), nullable=False),
            sa.Column("version", sa.String(length=100), nullable=False),
            sa.Column("artifact", sa.String(length=1000), nullable=False),
            sa.Column("artifact_url", sa.Text(), nullable=False),
            sa.Column("digest", sa.String(length=64), nullable=False),
            sa.Column("notes", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("evidence", sa.JSON()),
            sa.Column("created_by", sa.BigInteger(), nullable=False),
            sa.Column("submitted_by", sa.BigInteger()),
            sa.Column("decision_by", sa.BigInteger()),
            sa.Column("decision_remark", sa.Text()),
            sa.Column("decision_at", sa.DateTime()),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("project_id", "version", name="uk_delivery_project_version"),
        )
        op.create_index("ix_devops_delivery_releases_build_id", "devops_delivery_releases", ["build_id"])
    if "devops_deployment_records" not in tables:
        op.create_table(
            "devops_deployment_records",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("project_id", sa.BigInteger(), nullable=False),
            sa.Column("release_id", sa.BigInteger(), nullable=False),
            sa.Column("environment_id", sa.BigInteger(), nullable=False),
            sa.Column("run_id", sa.BigInteger(), nullable=False, unique=True),
            sa.Column("previous_id", sa.BigInteger()),
            sa.Column("action", sa.String(length=32), nullable=False),
            sa.Column("requested_by", sa.BigInteger(), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("snapshot", sa.JSON(), nullable=False),
            sa.Column("finished_at", sa.DateTime()),
            sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_devops_deployment_records_environment_id", "devops_deployment_records", ["environment_id"])
        op.create_index("ix_devops_deployment_records_project_id", "devops_deployment_records", ["project_id"])


def downgrade():
    op.drop_table("devops_deployment_records")
    op.drop_table("devops_delivery_releases")
    op.drop_table("devops_delivery_environments")
    op.drop_table("devops_repository_pulls")
    op.drop_table("devops_repository_pipelines")
    op.drop_table("devops_delivery_actions")
    op.drop_table("devops_repository_events")
    op.drop_table("devops_repository_links")
