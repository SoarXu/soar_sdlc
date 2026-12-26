"""Add CD deployment settings to repository pipelines."""
from alembic import op
import sqlalchemy as sa

revision = "20261224_002"
down_revision = "20261224_001"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("devops_repository_pipelines")}
    if "cd_job_id" not in cols:
        op.add_column("devops_repository_pipelines", sa.Column("cd_job_id", sa.BigInteger(), nullable=True))
    if "auto_deploy_test" not in cols:
        op.add_column("devops_repository_pipelines", sa.Column("auto_deploy_test", sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    op.drop_column("devops_repository_pipelines", "auto_deploy_test")
    op.drop_column("devops_repository_pipelines", "cd_job_id")
