import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from app.db.session import Base


def test_delivery_migration_preserves_existing_tables_and_matches_models():
    file = Path(__file__).parents[1] / "alembic/versions/20261215_001_devops_delivery.py"
    assert file.exists()
    spec = importlib.util.spec_from_file_location("devops_delivery", file)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261214_001"
    with sa.create_engine("sqlite://").begin() as db:
        db.exec_driver_sql("CREATE TABLE devops_pull_requests (id INTEGER PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO devops_pull_requests VALUES (19)")
        migration.op = Operations(MigrationContext.configure(db))
        migration.upgrade()
        migration.upgrade()
        inspector = sa.inspect(db)
        tables = set(inspector.get_table_names()) - {"devops_pull_requests"}
        assert len(tables) == 8
        for name in tables:
            table = Base.metadata.tables[name]
            assert {col["name"] for col in inspector.get_columns(name)} == set(table.c.keys())
            assert {idx["name"] for idx in inspector.get_indexes(name)} == {idx.name for idx in table.indexes}
            assert {tuple(u["column_names"]) for u in inspector.get_unique_constraints(name)} == {
                tuple(c.columns.keys()) for c in table.constraints if isinstance(c, sa.UniqueConstraint)
            }
        migration.downgrade()
        assert sa.inspect(db).get_table_names() == ["devops_pull_requests"]
        assert db.exec_driver_sql("SELECT id FROM devops_pull_requests").scalar() == 19
