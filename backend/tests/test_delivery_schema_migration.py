import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from app.db.session import Base


def test_merge_only_migration_preserves_old_reviews_until_the_remote_is_verified():
    file = Path(__file__).parents[1] / "alembic/versions/20261222_001_merge_only_commits.py"
    assert file.exists()
    spec = importlib.util.spec_from_file_location("merge_only_commits", file)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261215_001"
    with sa.create_engine("sqlite://").begin() as db:
        db.exec_driver_sql("CREATE TABLE devops_commits (id INTEGER PRIMARY KEY, review_status VARCHAR(32))")
        db.exec_driver_sql("INSERT INTO devops_commits VALUES (1, 'approved')")
        migration.op = Operations(MigrationContext.configure(db))
        migration.upgrade()
        migration.upgrade()
        assert db.exec_driver_sql("SELECT review_status, is_merge_only FROM devops_commits").one() == ("approved", 0)
        migration.downgrade()
        assert db.exec_driver_sql("SELECT * FROM devops_commits").one() == (1, "approved")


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
        # Compare the current ORM to the schema after all delivery revisions.
        for revision in ("20261224_001_merge_policy", "20261224_002_pipeline_cd",
                         "20261224_003_pipeline_branches", "20261224_004_release_artifacts"):
            spec = importlib.util.spec_from_file_location(revision, file.with_name(revision + ".py"))
            step = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(step)
            step.op = migration.op
            step.upgrade()
            step.upgrade()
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
