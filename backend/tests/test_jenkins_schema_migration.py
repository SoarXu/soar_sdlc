import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from app.db.session import Base


def test_jenkins_migration_is_additive_and_can_follow_runtime_table_creation():
    file = Path(__file__).parents[1] / "alembic/versions/20261214_001_jenkins_connections.py"
    assert file.exists()
    spec = importlib.util.spec_from_file_location("jenkins_migration", file)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261201_001"
    with sa.create_engine("sqlite://").begin() as db:
        db.exec_driver_sql("CREATE TABLE devops_jenkins_jobs (id INTEGER PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO devops_jenkins_jobs VALUES (42)")
        migration.op = Operations(MigrationContext.configure(db))
        migration.upgrade()
        migration.upgrade()
        for suffix in ("connections", "bindings", "runs"):
            name = "devops_jenkins_" + suffix
            assert {col["name"] for col in sa.inspect(db).get_columns(name)} == set(Base.metadata.tables[name].c.keys())
        migration.downgrade()
        assert sa.inspect(db).get_table_names() == ["devops_jenkins_jobs"]
        assert db.exec_driver_sql("SELECT id FROM devops_jenkins_jobs").scalar() == 42
