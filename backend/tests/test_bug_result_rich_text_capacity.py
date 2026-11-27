import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import event, inspect, text

from app.db.schema import _ensure_bug_rich_text_capacity
from app.db.session import engine


@pytest.mark.parametrize("upgrade_method", ["runtime", "migration"])
def test_bug_result_capacity_upgrades_existing_text_and_is_idempotent(monkeypatch, upgrade_method):
    # conftest binds engine to an isolated, freshly recreated *_test database.
    assert engine.url.database.endswith("_test")
    with engine.begin() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM bugs")).scalar_one() == 0
        connection.execute(text("ALTER TABLE bugs MODIFY COLUMN actual_result TEXT NULL"))
        connection.execute(text("ALTER TABLE bugs MODIFY COLUMN expected_result TEXT NULL"))

    if upgrade_method == "runtime":
        upgrade = lambda: _ensure_bug_rich_text_capacity(engine)
    else:
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        path = Path(__file__).resolve().parents[1] / "alembic/versions/20261127_001_bug_result_rich_text_capacity.py"
        spec = importlib.util.spec_from_file_location("bug_result_capacity_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        monkeypatch.setattr(migration.context, "is_offline_mode", lambda: False)

        def upgrade():
            with engine.begin() as connection:
                migration.op = Operations(MigrationContext.configure(connection))
                migration.upgrade()

    upgrade()
    types = {column["name"]: column["type"].__class__.__name__.upper() for column in inspect(engine).get_columns("bugs")}
    assert types["actual_result"] == "MEDIUMTEXT"
    assert types["expected_result"] == "MEDIUMTEXT"
    statements = []

    def capture_statement(_connection, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture_statement)
    try:
        upgrade()
    finally:
        event.remove(engine, "before_cursor_execute", capture_statement)
    assert not any(statement.lstrip().upper().startswith("ALTER TABLE") for statement in statements)
