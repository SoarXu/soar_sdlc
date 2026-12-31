"""Distinguish cancelled LDAP sync from a temporary directory disablement."""

from alembic import op
import sqlalchemy as sa


revision = "20261231_001"
down_revision = "20261224_004"
branch_labels = None
depends_on = None


def upgrade():
    columns = sa.inspect(op.get_bind()).get_columns("users")
    if not any(c["name"] == "ldap_sync_cancelled_at" for c in columns):
        op.add_column("users", sa.Column("ldap_sync_cancelled_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("users", "ldap_sync_cancelled_at")
