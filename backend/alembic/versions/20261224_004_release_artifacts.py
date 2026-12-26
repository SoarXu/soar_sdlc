"""Store multiple artifacts in one delivery release."""
from alembic import op
import sqlalchemy as sa

revision = "20261224_004"
down_revision = "20261224_003"
branch_labels = None
depends_on = None

def upgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("devops_delivery_releases")}
    if "artifacts" not in cols:
        op.add_column("devops_delivery_releases", sa.Column("artifacts", sa.JSON(), nullable=True))

def downgrade():
    op.drop_column("devops_delivery_releases", "artifacts")
