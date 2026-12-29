"""Allow one repository pipeline per target branch."""
from alembic import op
import sqlalchemy as sa

revision = "20261224_003"
down_revision = "20261224_002"
branch_labels = None
depends_on = None


def _sqlite_unique(old_name, new_name, columns):
    table = "devops_repository_pipelines"
    existing = sa.inspect(op.get_bind()).get_unique_constraints(table)
    if any(row["column_names"] == columns for row in existing):
        return
    # The initial SQLite schema declared repository_id UNIQUE without a name.
    with op.batch_alter_table(table, naming_convention={"uq": "%(column_0_name)s"}) as batch:
        batch.drop_constraint(old_name, type_="unique")
        batch.create_unique_constraint(new_name, columns)


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        return _sqlite_unique("repository_id", "uk_repository_pipeline_branch", ["repository_id", "target_branch"])
    indexes = {row["name"] for row in sa.inspect(bind).get_indexes("devops_repository_pipelines")}
    if "repository_id" in indexes:
        op.drop_index("repository_id", table_name="devops_repository_pipelines")
    if "uk_repository_pipeline_branch" not in indexes:
        op.create_unique_constraint("uk_repository_pipeline_branch", "devops_repository_pipelines",
                                    ["repository_id", "target_branch"])

def downgrade():
    if op.get_bind().dialect.name == "sqlite":
        return _sqlite_unique("uk_repository_pipeline_branch", "repository_id", ["repository_id"])
    op.drop_constraint("uk_repository_pipeline_branch", "devops_repository_pipelines", type_="unique")
    op.create_unique_constraint("repository_id", "devops_repository_pipelines", ["repository_id"])
