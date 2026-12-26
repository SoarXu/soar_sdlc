"""Allow one repository pipeline per target branch."""
from alembic import op
import sqlalchemy as sa

revision = "20261224_003"
down_revision = "20261224_002"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    indexes = {row["name"] for row in sa.inspect(bind).get_indexes("devops_repository_pipelines")}
    if "repository_id" in indexes:
        op.drop_index("repository_id", table_name="devops_repository_pipelines")
    if "uk_repository_pipeline_branch" not in indexes:
        op.create_unique_constraint("uk_repository_pipeline_branch", "devops_repository_pipelines",
                                    ["repository_id", "target_branch"])

def downgrade():
    op.drop_constraint("uk_repository_pipeline_branch", "devops_repository_pipelines", type_="unique")
    op.create_unique_constraint("repository_id", "devops_repository_pipelines", ["repository_id"])
