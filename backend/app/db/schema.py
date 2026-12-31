from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


WORKFLOW_FOREIGN_KEYS = (
    ("workflow_definitions", "initial_state_id", "workflow_states", "id", "fk_workflow_definitions_initial_state", "RESTRICT"),
    ("workflow_states", "definition_id", "workflow_definitions", "id", "fk_workflow_states_definition", "CASCADE"),
    ("workflow_transitions", "definition_id", "workflow_definitions", "id", "fk_workflow_transitions_definition", "CASCADE"),
    ("workflow_transitions", "from_state_id", "workflow_states", "id", "fk_workflow_transitions_from_state_id", "RESTRICT"),
    ("workflow_transitions", "to_state_id", "workflow_states", "id", "fk_workflow_transitions_to_state_id", "RESTRICT"),
    ("requirements", "workflow_definition_id", "workflow_definitions", "id", "fk_requirements_workflow_definition", "RESTRICT"),
    ("requirements", "current_state_id", "workflow_states", "id", "fk_requirements_current_state", "RESTRICT"),
    ("tasks", "workflow_definition_id", "workflow_definitions", "id", "fk_tasks_workflow_definition", "RESTRICT"),
    ("tasks", "current_state_id", "workflow_states", "id", "fk_tasks_current_state", "RESTRICT"),
    ("bugs", "workflow_definition_id", "workflow_definitions", "id", "fk_bugs_workflow_definition", "RESTRICT"),
    ("bugs", "current_state_id", "workflow_states", "id", "fk_bugs_current_state", "RESTRICT"),
    ("projects", "workflow_definition_id", "workflow_definitions", "id", "fk_projects_workflow_definition", "RESTRICT"),
    ("projects", "current_state_id", "workflow_states", "id", "fk_projects_current_state", "RESTRICT"),
    ("iterations", "workflow_definition_id", "workflow_definitions", "id", "fk_iterations_workflow_definition", "RESTRICT"),
    ("iterations", "current_state_id", "workflow_states", "id", "fk_iterations_current_state", "RESTRICT"),
)
FINAL_WORKFLOW_ID_COLUMNS = {
    **{
        table_name: ("workflow_definition_id", "current_state_id")
        for table_name in ("requirements", "tasks", "bugs", "projects", "iterations")
    },
    "workflow_transitions": ("from_state_id", "to_state_id"),
}
LEGACY_WORKFLOW_COLUMNS = {
    "projects": ("status",),
    "iterations": ("status",),
    "workflow_states": ("status_key",),
    "workflow_transitions": ("from_status", "to_status"),
}

PROGRAM_NAME_SCOPE_COLUMN = "program_name_scope"
PROGRAM_NAME_NORMALIZED_COLUMN = "program_name_normalized"
PROGRAM_NAME_UNIQUE_INDEX = "uk_program_name_scope_normalized"
PROGRAM_NAME_NORMALIZATION_SQL = (
    "LOWER(REGEXP_REPLACE({value}, '^[[:space:]]+|[[:space:]]+$', ''))"
)


def _is_mysql_family(engine: Engine) -> bool:
    return engine.dialect.name in {"mysql", "mariadb"}


def _ensure_test_case_rich_text_capacity(engine: Engine) -> None:
    if not _is_mysql_family(engine) or "test_cases" not in inspect(engine).get_table_names():
        return
    columns = {column["name"]: column for column in inspect(engine).get_columns("test_cases")}
    statements = [
        f"ALTER TABLE test_cases MODIFY COLUMN {name} MEDIUMTEXT NULL"
        for name in ("precondition", "steps_content", "expected_result")
        if name in columns and columns[name]["type"].__class__.__name__.upper() != "MEDIUMTEXT"
    ]
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))


def _ensure_bug_rich_text_capacity(engine: Engine) -> None:
    if not _is_mysql_family(engine) or "bugs" not in inspect(engine).get_table_names():
        return
    columns = {column["name"]: column for column in inspect(engine).get_columns("bugs")}
    statements = [
        f"ALTER TABLE bugs MODIFY COLUMN {name} MEDIUMTEXT NULL"
        for name in ("reproduce_steps", "expected_result", "actual_result")
        if name in columns and columns[name]["type"].__class__.__name__.upper() in {"TEXT", "TINYTEXT"}
    ]
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))


def _format_program_name_duplicates(rows) -> str:
    groups: list[str] = []
    for row in rows:
        values = getattr(row, "_mapping", row)
        if isinstance(values, tuple):
            scope, normalized_name, ids, names = values
        else:
            scope = values["scope"]
            normalized_name = values["normalized_name"]
            ids = values["ids"]
            names = values["names"]
        groups.append(
            f"scope={scope}, normalized_name={normalized_name!r}, ids=[{ids}], names=[{names}]"
        )
    return "; ".join(groups)


def _require_no_duplicate_active_program_names(engine: Engine) -> None:
    duplicate_statement = text(
        "SELECT COALESCE(parent_id, 0) AS scope, "
        + PROGRAM_NAME_NORMALIZATION_SQL.format(value="name")
        + " AS normalized_name, "
        "GROUP_CONCAT(id ORDER BY id) AS ids, "
        "GROUP_CONCAT(name ORDER BY id SEPARATOR ' | ') AS names "
        "FROM programs WHERE deleted = 0 "
        "GROUP BY COALESCE(parent_id, 0), "
        + PROGRAM_NAME_NORMALIZATION_SQL.format(value="name")
        + " HAVING COUNT(*) > 1"
    )
    with engine.begin() as connection:
        duplicates = connection.execute(duplicate_statement).all()
    if duplicates:
        raise RuntimeError(
            "Cannot add the program name uniqueness constraint because active duplicate "
            "program names exist: "
            + _format_program_name_duplicates(duplicates)
        )


def _ensure_program_name_uniqueness_schema(engine: Engine) -> None:
    """Install the MySQL active-program-name uniqueness backstop without touching SQLite."""
    if not _is_mysql_family(engine):
        return

    inspector = inspect(engine)
    if "programs" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("programs")}
    indexes = inspector.get_indexes("programs")
    matching_index = next(
        (
            index
            for index in indexes
            if index.get("name") == PROGRAM_NAME_UNIQUE_INDEX
        ),
        None,
    )
    if matching_index:
        if (
            matching_index.get("unique")
            and matching_index.get("column_names")
            == [PROGRAM_NAME_SCOPE_COLUMN, PROGRAM_NAME_NORMALIZED_COLUMN]
        ):
            return
        raise RuntimeError(
            f"Program name index {PROGRAM_NAME_UNIQUE_INDEX!r} has an incompatible definition; "
            "expected a unique index on "
            f"({PROGRAM_NAME_SCOPE_COLUMN}, {PROGRAM_NAME_NORMALIZED_COLUMN})"
        )
    alternate_index = next(
        (
            index
            for index in indexes
            if index.get("column_names") == [PROGRAM_NAME_SCOPE_COLUMN, PROGRAM_NAME_NORMALIZED_COLUMN]
        ),
        None,
    )
    if alternate_index:
        raise RuntimeError(
            f"Program name index {alternate_index.get('name')!r} is not the required "
            f"canonical index {PROGRAM_NAME_UNIQUE_INDEX!r}"
        )

    _require_no_duplicate_active_program_names(engine)
    with engine.begin() as connection:
        if PROGRAM_NAME_SCOPE_COLUMN not in columns:
            connection.execute(
                text(
                    "ALTER TABLE programs ADD COLUMN program_name_scope "
                    "BIGINT GENERATED ALWAYS AS "
                    "(CASE WHEN deleted = 0 THEN COALESCE(parent_id, 0) ELSE NULL END) STORED"
                )
            )
        if PROGRAM_NAME_NORMALIZED_COLUMN not in columns:
            connection.execute(
                text(
                    "ALTER TABLE programs ADD COLUMN program_name_normalized "
                    "VARCHAR(150) GENERATED ALWAYS AS "
                    "(CASE WHEN deleted = 0 THEN "
                    "LOWER(REGEXP_REPLACE(name, '^[[:space:]]+|[[:space:]]+$', '')) "
                    "ELSE NULL END) STORED"
                )
            )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX uk_program_name_scope_normalized ON programs "
                "(program_name_scope, program_name_normalized)"
            )
        )


def _ensure_ldap_user_identity_schema(engine: Engine) -> None:
    if not _is_mysql_family(engine) or "users" not in inspect(engine).get_table_names():
        return
    _ensure_column(engine, "users", "employee_no", "ALTER TABLE users ADD COLUMN employee_no VARCHAR(64) NULL")
    _ensure_column(engine, "users", "auth_source", "ALTER TABLE users ADD COLUMN auth_source VARCHAR(16) NOT NULL DEFAULT 'local'")
    _ensure_column(engine, "users", "ldap_external_id", "ALTER TABLE users ADD COLUMN ldap_external_id VARCHAR(255) NULL")
    _ensure_column(engine, "users", "ldap_dn", "ALTER TABLE users ADD COLUMN ldap_dn VARCHAR(512) NULL")
    _ensure_column(engine, "users", "ldap_last_synced_at", "ALTER TABLE users ADD COLUMN ldap_last_synced_at DATETIME NULL")
    _ensure_column(engine, "users", "ldap_sync_cancelled_at", "ALTER TABLE users ADD COLUMN ldap_sync_cancelled_at DATETIME NULL")

    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("users")}
    indexes = inspector.get_indexes("users")
    with engine.begin() as connection:
        for index in indexes:
            if index.get("unique") and index.get("column_names") == ["employee_no"]:
                index_name = str(index["name"]).replace("`", "``")
                connection.execute(text(f"DROP INDEX `{index_name}` ON users"))
        if "active_employee_no" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE users ADD COLUMN active_employee_no VARCHAR(64) "
                    "GENERATED ALWAYS AS (CASE WHEN deleted = 0 AND is_active = 1 "
                    "AND employee_no IS NOT NULL AND TRIM(employee_no) <> '' "
                    "THEN employee_no ELSE NULL END) STORED"
                )
            )
        if not any(index.get("name") == "uq_users_active_employee_no" for index in indexes):
            connection.execute(text("CREATE UNIQUE INDEX uq_users_active_employee_no ON users (active_employee_no)"))
        if not any(index.get("unique") and index.get("column_names") == ["ldap_external_id"] for index in indexes):
            connection.execute(text("CREATE UNIQUE INDEX uq_users_ldap_external_id ON users (ldap_external_id)"))
        connection.execute(text("UPDATE users SET auth_source = 'local' WHERE auth_source IS NULL OR auth_source = ''"))


def _ensure_ldap_integration_schema(engine: Engine) -> None:
    if not _is_mysql_family(engine):
        return
    if "ldap_integration_config" in inspect(engine).get_table_names():
        column_definitions = {
            "enabled": "TINYINT(1) NOT NULL DEFAULT 0",
            "protocol": "VARCHAR(8) NOT NULL DEFAULT 'ldaps'",
            "host": "VARCHAR(255) NOT NULL DEFAULT ''",
            "port": "INT NOT NULL DEFAULT 636",
            "connect_timeout": "INT NOT NULL DEFAULT 5",
            "base_dn": "VARCHAR(512) NOT NULL DEFAULT ''",
            "bind_username": "VARCHAR(512) NOT NULL DEFAULT ''",
            "bind_password_encrypted": "TEXT NULL",
            "user_base_dn": "VARCHAR(512) NULL",
            "user_filter": "VARCHAR(1000) NOT NULL DEFAULT '(&(objectCategory=person)(objectClass=user))'",
            "exclude_disabled": "TINYINT(1) NOT NULL DEFAULT 1",
            "page_size": "INT NOT NULL DEFAULT 50",
            "username_attribute": "VARCHAR(64) NOT NULL DEFAULT 'sAMAccountName'",
            "employee_no_attribute": "VARCHAR(64) NOT NULL DEFAULT 'employeeID'",
            "full_name_attribute": "VARCHAR(64) NOT NULL DEFAULT 'displayName'",
            "email_attribute": "VARCHAR(64) NOT NULL DEFAULT 'mail'",
            "mobile_attribute": "VARCHAR(64) NOT NULL DEFAULT 'mobile'",
            "department_attribute": "VARCHAR(64) NOT NULL DEFAULT 'department'",
            "external_id_attribute": "VARCHAR(64) NOT NULL DEFAULT 'objectGUID'",
            "tested_fingerprint": "VARCHAR(64) NULL",
            "tested_at": "DATETIME NULL",
            "create_time": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
            "update_time": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP",
        }
        for column_name, definition in column_definitions.items():
            _ensure_column(
                engine,
                "ldap_integration_config",
                column_name,
                f"ALTER TABLE ldap_integration_config ADD COLUMN {column_name} {definition}",
            )
        constraints = inspect(engine).get_check_constraints("ldap_integration_config")
        if not any(item.get("name") == "ck_ldap_integration_config_singleton" for item in constraints):
            with engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE ldap_integration_config MODIFY COLUMN id BIGINT NOT NULL"
                ))
                connection.execute(text(
                    "ALTER TABLE ldap_integration_config ADD CONSTRAINT "
                    "ck_ldap_integration_config_singleton CHECK (id = 1)"
                ))
        return
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE ldap_integration_config ("
            "id BIGINT NOT NULL PRIMARY KEY, enabled TINYINT(1) NOT NULL DEFAULT 0, "
            "protocol VARCHAR(8) NOT NULL DEFAULT 'ldaps', host VARCHAR(255) NOT NULL, "
            "port INT NOT NULL DEFAULT 636, connect_timeout INT NOT NULL DEFAULT 5, "
            "base_dn VARCHAR(512) NOT NULL, bind_username VARCHAR(512) NOT NULL, "
            "bind_password_encrypted TEXT NOT NULL, user_base_dn VARCHAR(512) NULL, "
            "user_filter VARCHAR(1000) NOT NULL, exclude_disabled TINYINT(1) NOT NULL DEFAULT 1, "
            "page_size INT NOT NULL DEFAULT 50, username_attribute VARCHAR(64) NOT NULL DEFAULT 'sAMAccountName', "
            "employee_no_attribute VARCHAR(64) NOT NULL DEFAULT 'employeeID', "
            "full_name_attribute VARCHAR(64) NOT NULL DEFAULT 'displayName', email_attribute VARCHAR(64) NOT NULL DEFAULT 'mail', "
            "mobile_attribute VARCHAR(64) NOT NULL DEFAULT 'mobile', department_attribute VARCHAR(64) NOT NULL DEFAULT 'department', "
            "external_id_attribute VARCHAR(64) NOT NULL DEFAULT 'objectGUID', tested_fingerprint VARCHAR(64) NULL, "
            "tested_at DATETIME NULL, create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, "
            "CONSTRAINT ck_ldap_integration_config_singleton CHECK (id = 1)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LDAP integration configuration'"
        ))


def _ensure_ldap_sync_audit_schema(engine: Engine) -> None:
    if not _is_mysql_family(engine):
        return
    tables = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        if "ldap_sync_runs" not in tables:
            connection.execute(text(
                "CREATE TABLE ldap_sync_runs ("
                "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, initiated_by_user_id BIGINT NULL, "
                "status VARCHAR(24) NOT NULL DEFAULT 'running', total_count INT NOT NULL DEFAULT 0, "
                "created_count INT NOT NULL DEFAULT 0, bound_count INT NOT NULL DEFAULT 0, "
                "updated_count INT NOT NULL DEFAULT 0, skipped_count INT NOT NULL DEFAULT 0, "
                "failed_count INT NOT NULL DEFAULT 0, started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "completed_at DATETIME NULL, CONSTRAINT fk_ldap_sync_runs_user "
                "FOREIGN KEY (initiated_by_user_id) REFERENCES users(id) ON DELETE SET NULL"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            ))
        if "ldap_sync_items" not in tables:
            connection.execute(text(
                "CREATE TABLE ldap_sync_items ("
                "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, run_id BIGINT NOT NULL, "
                "external_id VARCHAR(255) NOT NULL, decision VARCHAR(16) NOT NULL, "
                "status VARCHAR(16) NOT NULL, user_id BIGINT NULL, message VARCHAR(500) NULL, "
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "INDEX ix_ldap_sync_items_run_id (run_id), "
                "CONSTRAINT fk_ldap_sync_items_run FOREIGN KEY (run_id) REFERENCES ldap_sync_runs(id) ON DELETE CASCADE, "
                "CONSTRAINT fk_ldap_sync_items_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            ))

    run_columns = {
        "initiated_by_user_id": "BIGINT NULL", "status": "VARCHAR(24) NOT NULL DEFAULT 'running'",
        "total_count": "INT NOT NULL DEFAULT 0", "created_count": "INT NOT NULL DEFAULT 0",
        "bound_count": "INT NOT NULL DEFAULT 0", "updated_count": "INT NOT NULL DEFAULT 0",
        "skipped_count": "INT NOT NULL DEFAULT 0", "failed_count": "INT NOT NULL DEFAULT 0",
        "started_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP", "completed_at": "DATETIME NULL",
    }
    item_columns = {
        "run_id": "BIGINT NOT NULL", "external_id": "VARCHAR(255) NOT NULL",
        "decision": "VARCHAR(16) NOT NULL", "status": "VARCHAR(16) NOT NULL",
        "user_id": "BIGINT NULL", "message": "VARCHAR(500) NULL",
        "create_time": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
    }
    for column_name, definition in run_columns.items():
        _ensure_column(engine, "ldap_sync_runs", column_name, f"ALTER TABLE ldap_sync_runs ADD COLUMN {column_name} {definition}")
    for column_name, definition in item_columns.items():
        _ensure_column(engine, "ldap_sync_items", column_name, f"ALTER TABLE ldap_sync_items ADD COLUMN {column_name} {definition}")


def _ensure_column(engine: Engine, table: str, col: str, ddl: str, index_ddl: str | None = None) -> None:
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns(table)}
    if col not in columns:
        with engine.begin() as conn:
            conn.execute(text(ddl))
            if index_ddl:
                conn.execute(text(index_ddl))


def _ensure_work_item_proposer_text(
    engine: Engine,
    table: str,
    legacy_column: str,
) -> None:
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    if table not in table_names:
        return
    columns = {column["name"] for column in inspector.get_columns(table)}
    if "proposer" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    f"ALTER TABLE {table} ADD COLUMN proposer TEXT NULL "
                    "COMMENT '提出人' AFTER owner_id"
                )
            )
    if legacy_column in columns and "users" in table_names:
        with engine.begin() as connection:
            connection.execute(
                text(
                    f"UPDATE {table} AS item "
                    f"LEFT JOIN users AS account ON account.id = item.{legacy_column} "
                    "SET item.proposer = COALESCE(NULLIF(TRIM(account.full_name), ''), account.username) "
                    f"WHERE item.{legacy_column} IS NOT NULL "
                    "AND (item.proposer IS NULL OR TRIM(item.proposer) = '')"
                )
            )


def _ensure_varchar_length(engine: Engine, table: str, col: str, minimum_length: int, ddl: str) -> None:
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return
    column = next((item for item in inspector.get_columns(table) if item["name"] == col), None)
    if column and getattr(column["type"], "length", None) and column["type"].length < minimum_length:
        with engine.begin() as conn:
            conn.execute(text(ddl))


def _ensure_foreign_key(
    engine: Engine,
    table_name: str,
    column_name: str,
    target_table: str,
    target_column: str,
    constraint_name: str,
    on_delete: str,
) -> None:
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    if table_name not in table_names or target_table not in table_names:
        return
    columns = {column["name"] for column in inspector.get_columns(table_name)}
    target_columns = {column["name"] for column in inspector.get_columns(target_table)}
    if column_name not in columns or target_column not in target_columns:
        return

    for foreign_key in inspector.get_foreign_keys(table_name):
        matches_relation = (
            foreign_key["constrained_columns"] == [column_name]
            and foreign_key["referred_table"] == target_table
            and foreign_key["referred_columns"] == [target_column]
        )
        if matches_relation:
            actual_on_delete = str(
                (foreign_key.get("options") or {}).get("ondelete") or "RESTRICT"
            ).upper()
            expected_on_delete = on_delete.upper()
            if actual_on_delete != expected_on_delete:
                raise RuntimeError(
                    f"Foreign key {foreign_key.get('name') or constraint_name} uses "
                    f"ON DELETE {actual_on_delete}; expected {expected_on_delete}"
                )
            return
        if foreign_key.get("name") == constraint_name:
            raise RuntimeError(
                f"Foreign key {constraint_name} exists with a different relationship"
            )

    with engine.begin() as connection:
        connection.execute(
            text(
                f"ALTER TABLE {table_name} ADD CONSTRAINT {constraint_name} "
                f"FOREIGN KEY ({column_name}) REFERENCES {target_table} ({target_column}) "
                f"ON DELETE {on_delete}"
            )
        )


def _validate_final_workflow_schema(engine: Engine) -> None:
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    issues: list[str] = []

    for table_name, column_names in FINAL_WORKFLOW_ID_COLUMNS.items():
        if table_name not in table_names:
            issues.append(f"missing table {table_name}")
            continue
        columns = {column["name"]: column for column in inspector.get_columns(table_name)}
        for column_name in column_names:
            column = columns.get(column_name)
            if column is None:
                issues.append(f"missing column {table_name}.{column_name}")
            elif column.get("nullable", True):
                issues.append(f"nullable column {table_name}.{column_name}")

    for table_name, legacy_columns in LEGACY_WORKFLOW_COLUMNS.items():
        if table_name not in table_names:
            issues.append(f"missing table {table_name}")
            continue
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        for column_name in legacy_columns:
            if column_name in columns:
                issues.append(f"legacy column {table_name}.{column_name}")
    if "handler_transition_rules" in table_names:
        issues.append("legacy table handler_transition_rules")

    if issues:
        raise RuntimeError(
            "Runtime workflow schema is not finalized; run `alembic upgrade head`: "
            + "; ".join(sorted(set(issues)))
        )


def _history_open_lookup_index_exists(indexes: list[dict], canonical_name: str = "idx_wiih_object") -> bool:
    return any(
        index.get("column_names") == ["object_type", "object_id", "left_at"]
        for index in indexes
    )


def _ensure_status_operation_action_capacity(engine: Engine) -> None:
    if not _is_mysql_family(engine):
        return
    inspector = inspect(engine)
    if "status_operation_log" not in inspector.get_table_names():
        return
    column = next(
        (column for column in inspector.get_columns("status_operation_log") if column["name"] == "action"),
        None,
    )
    if column is not None and (getattr(column["type"], "length", None) or 0) < 64:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE status_operation_log MODIFY COLUMN action VARCHAR(64) NOT NULL"))


def ensure_runtime_schema(engine: Engine) -> None:
    _validate_final_workflow_schema(engine)
    for flag in ("require_work_item", "require_code_review", "require_build"):
        _ensure_column(engine, "devops_repository_links", flag,
                       f"ALTER TABLE devops_repository_links ADD COLUMN {flag} BOOLEAN NOT NULL DEFAULT 1")
    _ensure_column(engine, "devops_commits", "is_merge_only",
                   "ALTER TABLE devops_commits ADD COLUMN is_merge_only BOOLEAN NOT NULL DEFAULT 0")
    for name, kind in (("committer_name", "VARCHAR(150)"), ("parent_shas", "JSON"), ("merge_info", "JSON")):
        _ensure_column(engine, "devops_commits", name, f"ALTER TABLE devops_commits ADD COLUMN {name} {kind} NULL")
    _ensure_status_operation_action_capacity(engine)
    _ensure_program_name_uniqueness_schema(engine)
    _ensure_ldap_user_identity_schema(engine)
    _ensure_ldap_integration_schema(engine)
    _ensure_ldap_sync_audit_schema(engine)
    inspector0 = inspect(engine)
    if "status_operation_log" in inspector0.get_table_names():
        _ensure_column(
            engine,
            "status_operation_log",
            "operation_kind",
            "ALTER TABLE status_operation_log ADD COLUMN operation_kind VARCHAR(16) NOT NULL DEFAULT 'state' AFTER action",
        )
        with engine.begin() as conn:
            conn.execute(text(
                "UPDATE status_operation_log SET operation_kind = 'membership' "
                "WHERE action LIKE 'iteration\\_%' AND operation_kind <> 'membership'"
            ))
    if "iteration_completion_snapshots" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE iteration_completion_snapshots ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "iteration_id BIGINT UNSIGNED NOT NULL,"
                "action VARCHAR(32) NOT NULL,"
                "ended_at DATETIME NOT NULL,"
                "actor_id BIGINT UNSIGNED NULL,"
                "operation_log_id BIGINT UNSIGNED NOT NULL,"
                "iteration_snapshot JSON NOT NULL,"
                "counts JSON NOT NULL,"
                "terminal_counts JSON NOT NULL,"
                "items JSON NOT NULL,"
                "gate_result JSON NOT NULL,"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                "UNIQUE KEY uk_iteration_completion_snapshot_iteration (iteration_id),"
                "CONSTRAINT fk_iteration_completion_snapshot_iteration FOREIGN KEY (iteration_id) REFERENCES iterations (id) ON DELETE CASCADE"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='terminal iteration immutable snapshot'"
            ))
    else:
        for foreign_key in inspect(engine).get_foreign_keys("iteration_completion_snapshots"):
            if foreign_key.get("constrained_columns") == ["operation_log_id"]:
                with engine.begin() as conn:
                    conn.execute(text(
                        f"ALTER TABLE iteration_completion_snapshots DROP FOREIGN KEY {foreign_key['name']}"
                    ))
    if "work_item_iteration_history" in inspector0.get_table_names():
        _ensure_column(
            engine,
            "work_item_iteration_history",
            "title_snapshot",
            "ALTER TABLE work_item_iteration_history ADD COLUMN title_snapshot VARCHAR(255) NULL COMMENT '离开时标题快照' AFTER leave_reason",
        )
        _ensure_column(
            engine,
            "work_item_iteration_history",
            "state_id_snapshot",
            "ALTER TABLE work_item_iteration_history ADD COLUMN state_id_snapshot BIGINT UNSIGNED NULL COMMENT '离开时状态 ID' AFTER title_snapshot",
        )
        _ensure_column(
            engine,
            "work_item_iteration_history",
            "status_name_snapshot",
            "ALTER TABLE work_item_iteration_history ADD COLUMN status_name_snapshot VARCHAR(100) NULL COMMENT '离开时状态名称' AFTER state_id_snapshot",
        )
        _ensure_column(
            engine,
            "work_item_iteration_history",
            "owner_id_snapshot",
            "ALTER TABLE work_item_iteration_history ADD COLUMN owner_id_snapshot BIGINT UNSIGNED NULL COMMENT '离开时处理人' AFTER status_name_snapshot",
        )
        history_indexes = inspector0.get_indexes("work_item_iteration_history")
        canonical_index = next(
            (index for index in history_indexes if index.get("name") == "idx_wiih_object"),
            None,
        )
        if canonical_index and canonical_index.get("column_names") != ["object_type", "object_id", "left_at"]:
            with engine.begin() as conn:
                conn.execute(text("DROP INDEX idx_wiih_object ON work_item_iteration_history"))
            history_indexes = [index for index in history_indexes if index.get("name") != "idx_wiih_object"]
        if not _history_open_lookup_index_exists(history_indexes):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE INDEX idx_wiih_object "
                        "ON work_item_iteration_history (object_type, object_id, left_at)"
                    )
                )
        with engine.begin() as conn:
            for object_type, table_name in (("requirement", "requirements"), ("task", "tasks"), ("bug", "bugs")):
                if table_name not in inspector0.get_table_names():
                    continue
                conn.execute(
                    text(
                        "INSERT INTO work_item_iteration_history "
                        "(object_type, object_id, iteration_id, entered_at, enter_reason, migrated) "
                        f"SELECT :object_type, item.id, item.iteration_id, COALESCE(item.create_time, CURRENT_TIMESTAMP), "
                        "'migration', 1 "
                        f"FROM {table_name} item "
                        "WHERE item.iteration_id IS NOT NULL AND item.deleted = 0 "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM work_item_iteration_history history "
                        "WHERE history.object_type = :object_type AND history.object_id = item.id"
                        ")"
                    ),
                    {"object_type": object_type},
                )
    if "workflow_component_registry" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE workflow_component_registry ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "component_key VARCHAR(100) NOT NULL COMMENT '组件唯一标识',"
                "component_type VARCHAR(32) NOT NULL COMMENT 'trigger、condition、action',"
                "component_name VARCHAR(100) NOT NULL COMMENT '组件名称',"
                "description VARCHAR(500) NULL COMMENT '描述',"
                "object_type VARCHAR(64) NULL COMMENT '适用对象',"
                "handler_key VARCHAR(100) NOT NULL COMMENT '后端 handler 标识',"
                "config_schema JSON NULL COMMENT '参数配置 schema',"
                "enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用',"
                "is_system TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否系统内置',"
                "sort_order INT NOT NULL DEFAULT 100 COMMENT '排序',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',"
                "UNIQUE KEY uk_workflow_component_key (component_key),"
                "KEY idx_workflow_component_type (component_type, enabled)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工作流组件注册表'"
            ))

    _ensure_column(engine, "status_operation_log", "actor_name",
                   "ALTER TABLE status_operation_log ADD COLUMN actor_name VARCHAR(100) NULL COMMENT 'actor name snapshot' AFTER actor_id")
    _ensure_column(engine, "status_operation_log", "is_delegated",
                   "ALTER TABLE status_operation_log ADD COLUMN is_delegated TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'delegated operation' AFTER actor_name")
    _ensure_column(engine, "status_operation_log", "delegated_owner_id",
                   "ALTER TABLE status_operation_log ADD COLUMN delegated_owner_id BIGINT UNSIGNED NULL COMMENT 'delegated owner id' AFTER is_delegated")
    _ensure_column(engine, "status_operation_log", "delegated_owner_name",
                   "ALTER TABLE status_operation_log ADD COLUMN delegated_owner_name VARCHAR(100) NULL COMMENT 'delegated owner name snapshot' AFTER delegated_owner_id")
    _ensure_column(engine, "status_operation_log", "delegate_reason",
                   "ALTER TABLE status_operation_log ADD COLUMN delegate_reason VARCHAR(255) NULL COMMENT 'delegate reason' AFTER delegated_owner_name")
    _ensure_column(engine, "status_operation_log", "selected_values",
                   "ALTER TABLE status_operation_log ADD COLUMN selected_values JSON NULL COMMENT 'selected form values' AFTER delegate_reason")
    _ensure_column(engine, "status_operation_log", "default_target_status",
                   "ALTER TABLE status_operation_log ADD COLUMN default_target_status VARCHAR(64) NULL COMMENT 'default target status' AFTER selected_values")
    _ensure_column(engine, "status_operation_log", "resolved_target_status",
                   "ALTER TABLE status_operation_log ADD COLUMN resolved_target_status VARCHAR(64) NULL COMMENT 'resolved target status' AFTER default_target_status")
    _ensure_column(engine, "status_operation_log", "override_reason",
                   "ALTER TABLE status_operation_log ADD COLUMN override_reason VARCHAR(255) NULL COMMENT 'override reason' AFTER resolved_target_status")
    _ensure_column(engine, "status_operation_log", "next_owner_id",
                   "ALTER TABLE status_operation_log ADD COLUMN next_owner_id BIGINT UNSIGNED NULL COMMENT 'next owner id' AFTER override_reason")
    _ensure_column(engine, "status_operation_log", "next_owner_name",
                   "ALTER TABLE status_operation_log ADD COLUMN next_owner_name VARCHAR(100) NULL COMMENT 'next owner name snapshot' AFTER next_owner_id")
    _ensure_column(engine, "status_operation_log", "blocker_messages",
                   "ALTER TABLE status_operation_log ADD COLUMN blocker_messages JSON NULL COMMENT 'blocker messages' AFTER next_owner_name")
    _ensure_column(engine, "status_operation_log", "workflow_definition_id",
                   "ALTER TABLE status_operation_log ADD COLUMN workflow_definition_id BIGINT UNSIGNED NULL COMMENT 'workflow definition id' AFTER action",
                   "CREATE INDEX ix_status_operation_log_workflow_definition_id ON status_operation_log (workflow_definition_id)")
    _ensure_column(engine, "status_operation_log", "from_state_id",
                   "ALTER TABLE status_operation_log ADD COLUMN from_state_id BIGINT UNSIGNED NULL COMMENT 'from workflow state id' AFTER workflow_definition_id",
                   "CREATE INDEX ix_status_operation_log_from_state_id ON status_operation_log (from_state_id)")
    _ensure_column(engine, "status_operation_log", "to_state_id",
                   "ALTER TABLE status_operation_log ADD COLUMN to_state_id BIGINT UNSIGNED NULL COMMENT 'to workflow state id' AFTER from_state_id",
                   "CREATE INDEX ix_status_operation_log_to_state_id ON status_operation_log (to_state_id)")
    _ensure_column(engine, "status_operation_log", "from_state_name",
                   "ALTER TABLE status_operation_log ADD COLUMN from_state_name VARCHAR(100) NULL COMMENT 'from state name snapshot' AFTER to_state_id")
    _ensure_column(engine, "status_operation_log", "to_state_name",
                   "ALTER TABLE status_operation_log ADD COLUMN to_state_name VARCHAR(100) NULL COMMENT 'to state name snapshot' AFTER from_state_name")

    if "workflow_definitions" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE workflow_definitions ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "name VARCHAR(150) NOT NULL COMMENT 'workflow name',"
                "object_type VARCHAR(32) NOT NULL COMMENT 'requirement/task/bug',"
                "scope_type VARCHAR(32) NOT NULL DEFAULT 'system' COMMENT 'scope type',"
                "scope_id BIGINT UNSIGNED NULL COMMENT 'scope id',"
                "template_key VARCHAR(64) NULL COMMENT 'template key',"
                "parent_definition_id BIGINT UNSIGNED NULL COMMENT 'parent definition id',"
                "initial_state_id BIGINT UNSIGNED NULL COMMENT 'initial workflow state id',"
                "is_default_template TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'is default template',"
                "enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'enabled',"
                "version INT NOT NULL DEFAULT 1 COMMENT 'version',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'create time',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'update time',"
                "KEY idx_wfd_object_scope (object_type, scope_type, scope_id, enabled),"
                "KEY idx_wfd_template_key (template_key),"
                "KEY idx_wfd_parent_definition_id (parent_definition_id)"
                ",KEY ix_workflow_definitions_initial_state_id (initial_state_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='visual workflow definitions'"
            ))
    _ensure_column(engine, "workflow_definitions", "template_key",
                   "ALTER TABLE workflow_definitions ADD COLUMN template_key VARCHAR(64) NULL COMMENT 'template key' AFTER scope_id",
                   "CREATE INDEX idx_wfd_template_key ON workflow_definitions (template_key)")
    _ensure_column(engine, "workflow_definitions", "parent_definition_id",
                   "ALTER TABLE workflow_definitions ADD COLUMN parent_definition_id BIGINT UNSIGNED NULL COMMENT 'parent definition id' AFTER template_key",
                   "CREATE INDEX idx_wfd_parent_definition_id ON workflow_definitions (parent_definition_id)")
    _ensure_column(engine, "workflow_definitions", "is_default_template",
                   "ALTER TABLE workflow_definitions ADD COLUMN is_default_template TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'is default template' AFTER parent_definition_id")
    _ensure_column(engine, "workflow_definitions", "initial_state_id",
                   "ALTER TABLE workflow_definitions ADD COLUMN initial_state_id BIGINT UNSIGNED NULL COMMENT 'initial workflow state id' AFTER parent_definition_id",
                   "CREATE INDEX ix_workflow_definitions_initial_state_id ON workflow_definitions (initial_state_id)")

    if "workflow_states" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE workflow_states ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "definition_id BIGINT UNSIGNED NOT NULL COMMENT 'workflow definition id',"
                "status_name VARCHAR(100) NOT NULL COMMENT 'status name',"
                "category VARCHAR(32) NOT NULL DEFAULT 'normal' COMMENT 'status category',"
                "state_role VARCHAR(32) NULL COMMENT 'stable system state role',"
                "color VARCHAR(32) NOT NULL DEFAULT '#2563eb' COMMENT 'node color',"
                "x INT NOT NULL DEFAULT 0 COMMENT 'canvas x',"
                "y INT NOT NULL DEFAULT 0 COMMENT 'canvas y',"
                "sort_order INT NOT NULL DEFAULT 100 COMMENT 'sort order',"
                "enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'enabled',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'create time',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'update time',"
                "KEY idx_wfs_definition (definition_id),"
                "KEY idx_wfs_definition_role (definition_id, state_role)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='visual workflow states'"
            ))
    _ensure_column(engine, "workflow_states", "state_role",
                   "ALTER TABLE workflow_states ADD COLUMN state_role VARCHAR(32) NULL COMMENT 'stable system state role' AFTER category",
                   "CREATE INDEX ix_workflow_states_definition_state_role ON workflow_states (definition_id, state_role)")

    if "workflow_transitions" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE workflow_transitions ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "definition_id BIGINT UNSIGNED NOT NULL COMMENT 'workflow definition id',"
                "action_key VARCHAR(64) NOT NULL COMMENT 'action key',"
                "action_name VARCHAR(100) NOT NULL COMMENT 'action name',"
                "from_state_id BIGINT UNSIGNED NOT NULL COMMENT 'from workflow state id',"
                "to_state_id BIGINT UNSIGNED NOT NULL COMMENT 'to workflow state id',"
                "allowed_roles VARCHAR(255) NOT NULL DEFAULT '' COMMENT 'allowed roles',"
                "handler_rule JSON NULL COMMENT 'handler rule',"
                "trigger_config JSON NULL COMMENT 'trigger config',"
                "condition_config JSON NULL COMMENT 'condition config',"
                "validator_config JSON NULL COMMENT 'validator config',"
                "post_action_config JSON NULL COMMENT 'post action config',"
                "ui_config JSON NULL COMMENT 'ui config',"
                "form_config JSON NULL COMMENT 'form config',"
                "diagram_config JSON NULL COMMENT 'diagram routing config',"
                "enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'enabled',"
                "auto_disabled_by_state TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'disabled by state availability',"
                "sort_order INT NOT NULL DEFAULT 100 COMMENT 'sort order',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'create time',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'update time',"
                "KEY idx_wft_definition (definition_id),"
                "KEY idx_wft_action_state (definition_id, action_key, from_state_id, to_state_id)"
                ",KEY ix_workflow_transitions_from_state_id (from_state_id)"
                ",KEY ix_workflow_transitions_to_state_id (to_state_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='visual workflow transitions'"
            ))
    _ensure_column(engine, "workflow_transitions", "ui_config",
                   "ALTER TABLE workflow_transitions ADD COLUMN ui_config JSON NULL COMMENT 'ui config' AFTER post_action_config")
    _ensure_column(engine, "workflow_transitions", "form_config",
                   "ALTER TABLE workflow_transitions ADD COLUMN form_config JSON NULL COMMENT 'form config' AFTER ui_config")
    _ensure_column(engine, "workflow_transitions", "diagram_config",
                    "ALTER TABLE workflow_transitions ADD COLUMN diagram_config JSON NULL COMMENT 'diagram routing config' AFTER form_config")
    _ensure_column(engine, "workflow_transitions", "auto_disabled_by_state",
                   "ALTER TABLE workflow_transitions ADD COLUMN auto_disabled_by_state TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'disabled by state availability' AFTER enabled")

    _ensure_column(engine, "assignee_rule_configs", "lifecycle_status",
                   "ALTER TABLE assignee_rule_configs ADD COLUMN lifecycle_status VARCHAR(16) NOT NULL DEFAULT 'draft' COMMENT 'draft/enabled/disabled' AFTER description",
                   "CREATE INDEX ix_assignee_rule_configs_lifecycle_status ON assignee_rule_configs (lifecycle_status)")

    _ensure_column(engine, "programs", "parent_id",
                   "ALTER TABLE programs ADD COLUMN parent_id BIGINT UNSIGNED NULL COMMENT '父项目集 ID' AFTER id",
                   "CREATE INDEX idx_programs_parent ON programs (parent_id)")
    _ensure_column(engine, "programs", "planned_start_date",
                   "ALTER TABLE programs ADD COLUMN planned_start_date DATE NULL COMMENT '计划开始日期' AFTER department")
    _ensure_column(engine, "programs", "planned_end_date",
                   "ALTER TABLE programs ADD COLUMN planned_end_date DATE NULL COMMENT '计划结束日期' AFTER planned_start_date")
    _ensure_column(engine, "programs", "actual_start_date",
                   "ALTER TABLE programs ADD COLUMN actual_start_date DATE NULL COMMENT '实际开始日期' AFTER planned_end_date")
    _ensure_column(engine, "programs", "actual_end_date",
                   "ALTER TABLE programs ADD COLUMN actual_end_date DATE NULL COMMENT '实际结束日期' AFTER actual_start_date")
    _ensure_column(engine, "programs", "is_long_term",
                   "ALTER TABLE programs ADD COLUMN is_long_term TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否长期维护' AFTER actual_end_date")
    _ensure_column(engine, "programs", "deleted",
                   "ALTER TABLE programs ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")

    _ensure_column(engine, "projects", "parent_id",
                   "ALTER TABLE projects ADD COLUMN parent_id BIGINT UNSIGNED NULL COMMENT '父项目 ID' AFTER id",
                   "CREATE INDEX idx_projects_parent ON projects (parent_id)")
    _ensure_column(engine, "projects", "actual_start_date",
                   "ALTER TABLE projects ADD COLUMN actual_start_date DATE NULL COMMENT '实际开始日期' AFTER end_date")
    _ensure_column(engine, "projects", "actual_end_date",
                   "ALTER TABLE projects ADD COLUMN actual_end_date DATE NULL COMMENT '实际结束日期' AFTER actual_start_date")
    _ensure_column(engine, "projects", "is_long_term",
                   "ALTER TABLE projects ADD COLUMN is_long_term TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否长期维护' AFTER actual_end_date")
    _ensure_column(engine, "projects", "deleted",
                   "ALTER TABLE projects ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")
    _ensure_column(engine, "projects", "assignee_rule_config_id",
                   "ALTER TABLE projects ADD COLUMN assignee_rule_config_id BIGINT UNSIGNED NULL COMMENT '责任人规则配置ID' AFTER workflow_config_id")

    _ensure_column(engine, "requirements", "source_project_id",
                   "ALTER TABLE requirements ADD COLUMN source_project_id BIGINT UNSIGNED NULL COMMENT '来源项目 ID' AFTER project_id",
                   "CREATE INDEX idx_requirements_source_project ON requirements (source_project_id)")
    _ensure_work_item_proposer_text(engine, "requirements", "proposer_id")
    _ensure_column(engine, "requirements", "workflow_definition_id",
                   "ALTER TABLE requirements ADD COLUMN workflow_definition_id BIGINT UNSIGNED NULL COMMENT 'workflow definition id' AFTER proposer",
                   "CREATE INDEX ix_requirements_workflow_definition_id ON requirements (workflow_definition_id)")
    _ensure_column(engine, "requirements", "current_state_id",
                   "ALTER TABLE requirements ADD COLUMN current_state_id BIGINT UNSIGNED NULL COMMENT 'current workflow state id' AFTER workflow_definition_id",
                   "CREATE INDEX ix_requirements_current_state_id ON requirements (current_state_id)")
    _ensure_column(engine, "requirements", "lifecycle_phase",
                   "ALTER TABLE requirements ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER current_state_id")
    _ensure_column(engine, "requirements", "deleted",
                   "ALTER TABLE requirements ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")

    _ensure_column(engine, "tasks", "source_project_id",
                   "ALTER TABLE tasks ADD COLUMN source_project_id BIGINT UNSIGNED NULL COMMENT '来源项目 ID' AFTER project_id",
                   "CREATE INDEX idx_tasks_source_project ON tasks (source_project_id)")
    _ensure_column(engine, "tasks", "workflow_definition_id",
                   "ALTER TABLE tasks ADD COLUMN workflow_definition_id BIGINT UNSIGNED NULL COMMENT 'workflow definition id' AFTER owner_id",
                   "CREATE INDEX ix_tasks_workflow_definition_id ON tasks (workflow_definition_id)")
    _ensure_column(engine, "tasks", "current_state_id",
                   "ALTER TABLE tasks ADD COLUMN current_state_id BIGINT UNSIGNED NULL COMMENT 'current workflow state id' AFTER workflow_definition_id",
                   "CREATE INDEX ix_tasks_current_state_id ON tasks (current_state_id)")
    _ensure_column(engine, "tasks", "iteration_id",
                   "ALTER TABLE tasks ADD COLUMN iteration_id BIGINT UNSIGNED NULL COMMENT '直接关联迭代 ID' AFTER source_project_id",
                   "CREATE INDEX idx_tasks_iteration ON tasks (iteration_id)")
    _ensure_column(engine, "tasks", "lifecycle_phase",
                   "ALTER TABLE tasks ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER current_state_id")
    _ensure_column(engine, "tasks", "deleted",
                   "ALTER TABLE tasks ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")

    _ensure_column(engine, "bugs", "source_project_id",
                   "ALTER TABLE bugs ADD COLUMN source_project_id BIGINT UNSIGNED NULL COMMENT '来源项目 ID' AFTER project_id",
                   "CREATE INDEX idx_bugs_source_project ON bugs (source_project_id)")
    _ensure_work_item_proposer_text(engine, "bugs", "reporter_id")
    _ensure_bug_rich_text_capacity(engine)
    _ensure_column(engine, "bugs", "workflow_definition_id",
                   "ALTER TABLE bugs ADD COLUMN workflow_definition_id BIGINT UNSIGNED NULL COMMENT 'workflow definition id' AFTER proposer",
                   "CREATE INDEX ix_bugs_workflow_definition_id ON bugs (workflow_definition_id)")
    _ensure_column(engine, "bugs", "current_state_id",
                   "ALTER TABLE bugs ADD COLUMN current_state_id BIGINT UNSIGNED NULL COMMENT 'current workflow state id' AFTER workflow_definition_id",
                   "CREATE INDEX ix_bugs_current_state_id ON bugs (current_state_id)")
    _ensure_column(engine, "bugs", "iteration_id",
                   "ALTER TABLE bugs ADD COLUMN iteration_id BIGINT UNSIGNED NULL COMMENT '迭代 ID' AFTER source_project_id",
                   "CREATE INDEX idx_bugs_iteration ON bugs (iteration_id)")
    _ensure_column(engine, "bugs", "bug_type",
                   "ALTER TABLE bugs ADD COLUMN bug_type VARCHAR(64) NULL COMMENT 'Bug 类型' AFTER title")
    _ensure_column(engine, "bugs", "lifecycle_phase",
                   "ALTER TABLE bugs ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER current_state_id")
    _ensure_column(engine, "bugs", "resolution",
                   "ALTER TABLE bugs ADD COLUMN resolution VARCHAR(64) NULL COMMENT '解决结果' AFTER lifecycle_phase")
    _ensure_column(engine, "bugs", "resolve_time",
                   "ALTER TABLE bugs ADD COLUMN resolve_time DATETIME NULL COMMENT '解决时间' AFTER resolution")
    _ensure_column(engine, "bugs", "resolved_by",
                   "ALTER TABLE bugs ADD COLUMN resolved_by BIGINT UNSIGNED NULL COMMENT '解决人' AFTER resolve_time")
    _ensure_column(engine, "bugs", "verify_result",
                   "ALTER TABLE bugs ADD COLUMN verify_result VARCHAR(64) NULL COMMENT '验证结果' AFTER resolved_by")
    _ensure_column(engine, "bugs", "verify_time",
                   "ALTER TABLE bugs ADD COLUMN verify_time DATETIME NULL COMMENT '验证时间' AFTER verify_result")
    _ensure_column(engine, "bugs", "verified_by",
                   "ALTER TABLE bugs ADD COLUMN verified_by BIGINT UNSIGNED NULL COMMENT '验证人' AFTER verify_time")
    _ensure_column(engine, "bugs", "reopen_count",
                   "ALTER TABLE bugs ADD COLUMN reopen_count INT NOT NULL DEFAULT 0 COMMENT '重新打开次数' AFTER verified_by")
    _ensure_column(engine, "bugs", "close_reason",
                   "ALTER TABLE bugs ADD COLUMN close_reason VARCHAR(64) NULL COMMENT '关闭原因' AFTER reopen_count")
    _ensure_column(engine, "bugs", "deleted",
                   "ALTER TABLE bugs ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")

    if "object_watch" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE object_watch ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "object_type VARCHAR(64) NOT NULL COMMENT 'object type',"
                "object_id BIGINT UNSIGNED NOT NULL COMMENT 'object id',"
                "user_id BIGINT UNSIGNED NOT NULL COMMENT 'watch user id',"
                "source VARCHAR(32) NOT NULL DEFAULT 'manual' COMMENT 'watch source',"
                "enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'enabled',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'create time',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'update time',"
                "KEY idx_object_watch_object (object_type, object_id),"
                "KEY idx_object_watch_user (user_id, enabled)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='object watch relations'"
            ))

    if "work_item_comments" not in inspector0.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE work_item_comments ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "object_type VARCHAR(64) NOT NULL COMMENT 'object type',"
                "object_id BIGINT UNSIGNED NOT NULL COMMENT 'object id',"
                "author_id BIGINT UNSIGNED NOT NULL COMMENT 'author id',"
                "body TEXT NOT NULL COMMENT 'comment body',"
                "mentioned_user_ids JSON NULL COMMENT 'mentioned user ids',"
                "mentions_metadata JSON NULL COMMENT 'mention metadata',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'create time',"
                "update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'update time',"
                "KEY idx_work_item_comments_object (object_type, object_id),"
                "KEY idx_work_item_comments_author (author_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='work item comments'"
            ))

    _ensure_column(engine, "notifications", "category",
                   "ALTER TABLE notifications ADD COLUMN category VARCHAR(32) NOT NULL DEFAULT 'system' COMMENT 'notification category' AFTER object_id")
    _ensure_column(engine, "notifications", "source_type",
                   "ALTER TABLE notifications ADD COLUMN source_type VARCHAR(64) NULL COMMENT 'source object type' AFTER category")
    _ensure_column(engine, "notifications", "source_id",
                   "ALTER TABLE notifications ADD COLUMN source_id BIGINT UNSIGNED NULL COMMENT 'source object id' AFTER source_type")
    _ensure_column(engine, "notifications", "metadata_json",
                   "ALTER TABLE notifications ADD COLUMN metadata_json JSON NULL COMMENT 'notification metadata' AFTER source_id")

    _ensure_column(engine, "test_cases", "source_project_id",
                   "ALTER TABLE test_cases ADD COLUMN source_project_id BIGINT UNSIGNED NULL COMMENT '来源项目 ID' AFTER project_id",
                   "CREATE INDEX idx_test_cases_source_project ON test_cases (source_project_id)")
    _ensure_column(engine, "test_cases", "iteration_id",
                   "ALTER TABLE test_cases ADD COLUMN iteration_id BIGINT UNSIGNED NULL COMMENT '直接关联迭代 ID' AFTER requirement_id",
                   "CREATE INDEX idx_test_cases_iteration ON test_cases (iteration_id)")
    _ensure_column(engine, "test_cases", "test_scope",
                   "ALTER TABLE test_cases ADD COLUMN test_scope VARCHAR(64) NULL COMMENT '适用范围/测试环境' AFTER case_type")
    _ensure_column(engine, "test_cases", "test_scopes",
                   "ALTER TABLE test_cases ADD COLUMN test_scopes JSON NULL COMMENT '适用范围列表' AFTER test_scope")
    _ensure_column(engine, "test_cases", "steps_content",
                   "ALTER TABLE test_cases ADD COLUMN steps_content MEDIUMTEXT NULL COMMENT '整块富文本用例步骤' AFTER steps_json")
    _ensure_test_case_rich_text_capacity(engine)
    _ensure_column(engine, "test_cases", "last_execute_time",
                   "ALTER TABLE test_cases ADD COLUMN last_execute_time DATETIME NULL COMMENT '最近执行时间' AFTER expected_result")
    _ensure_column(engine, "test_cases", "last_execute_result",
                   "ALTER TABLE test_cases ADD COLUMN last_execute_result VARCHAR(32) NULL COMMENT '最近执行结果' AFTER last_execute_time")
    _ensure_column(engine, "test_cases", "lifecycle_phase",
                   "ALTER TABLE test_cases ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER status")
    _ensure_column(engine, "test_cases", "deleted",
                   "ALTER TABLE test_cases ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")

    inspector3 = inspect(engine)
    if "test_case_execution_log" not in inspector3.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE test_case_execution_log ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "test_case_id BIGINT UNSIGNED NOT NULL COMMENT '测试用例 ID',"
                "executor_id BIGINT UNSIGNED NULL COMMENT '执行人 ID',"
                "execute_time DATETIME NOT NULL COMMENT '执行时间',"
                "result VARCHAR(32) NOT NULL COMMENT '执行结果',"
                "steps_result_json JSON NULL COMMENT '步骤执行结果',"
                "create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='测试用例执行记录表'"
            ))
            conn.execute(text("CREATE INDEX idx_tcel_case ON test_case_execution_log (test_case_id)"))
            conn.execute(text("CREATE INDEX idx_tcel_execute_time ON test_case_execution_log (execute_time)"))

    _ensure_column(engine, "iterations", "deleted",
                   "ALTER TABLE iterations ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")
    _ensure_column(engine, "iterations", "actual_start_date",
                   "ALTER TABLE iterations ADD COLUMN actual_start_date DATE NULL COMMENT '实际开始日期' AFTER end_date")
    _ensure_column(engine, "iterations", "actual_end_date",
                   "ALTER TABLE iterations ADD COLUMN actual_end_date DATE NULL COMMENT '实际结束日期' AFTER actual_start_date")
    _ensure_column(engine, "iterations", "lifecycle_phase",
                   "ALTER TABLE iterations ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER current_state_id")
    # Make legacy project_id column nullable (replaced by iteration_projects table)
    inspector2 = inspect(engine)
    if "iterations" in inspector2.get_table_names():
        cols = {c["name"]: c for c in inspector2.get_columns("iterations")}
        if "project_id" in cols and not cols["project_id"].get("nullable", False):
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE iterations MODIFY COLUMN project_id BIGINT UNSIGNED NULL DEFAULT NULL"))

    # Create iteration_projects junction table if missing
    inspector = inspect(engine)
    if "iteration_projects" not in inspector.get_table_names():
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE iteration_projects ("
                "id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                "iteration_id BIGINT UNSIGNED NOT NULL COMMENT '迭代 ID',"
                "project_id BIGINT UNSIGNED NOT NULL COMMENT '项目 ID'"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='迭代-项目关联表'"
            ))
            conn.execute(text("CREATE INDEX idx_ip_iteration ON iteration_projects (iteration_id)"))
            conn.execute(text("CREATE INDEX idx_ip_project ON iteration_projects (project_id)"))

    _ensure_column(engine, "test_runs", "deleted",
                   "ALTER TABLE test_runs ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")
    _ensure_column(engine, "test_runs", "lifecycle_phase",
                   "ALTER TABLE test_runs ADD COLUMN lifecycle_phase VARCHAR(32) NOT NULL DEFAULT 'development' COMMENT '生命周期阶段' AFTER status")

    _ensure_column(engine, "users", "deleted",
                   "ALTER TABLE users ADD COLUMN deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否删除 0否1是' AFTER delete_time")
    _ensure_column(engine, "users", "must_change_password",
                   "ALTER TABLE users ADD COLUMN must_change_password TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否需要修改密码' AFTER is_active")

    if _is_mysql_family(engine) and "test_case_execution_log" in inspect(engine).get_table_names():
        from app.db.test_run_history import backfill_test_run_execution_history

        _ensure_column(engine, "test_case_execution_log", "test_run_id",
                       "ALTER TABLE test_case_execution_log ADD COLUMN test_run_id BIGINT NULL")
        _ensure_column(engine, "test_case_execution_log", "test_run_case_id",
                       "ALTER TABLE test_case_execution_log ADD COLUMN test_run_case_id BIGINT NULL")
        indexes = {item["name"] for item in inspect(engine).get_indexes("test_case_execution_log")}
        with engine.begin() as connection:
            if "ix_test_case_execution_log_test_run_case_id" not in indexes:
                connection.execute(text("CREATE INDEX ix_test_case_execution_log_test_run_case_id ON test_case_execution_log (test_run_case_id)"))
            if "ix_test_case_execution_log_case_time" not in indexes:
                connection.execute(text("CREATE INDEX ix_test_case_execution_log_case_time ON test_case_execution_log (test_case_id, execute_time, id)"))
            backfill_test_run_execution_history(connection)

    if "test_runs" in inspect(engine).get_table_names():
        from app.db.test_run_actual_times import backfill_test_run_actual_times

        for name in ("actual_started_at", "actual_completed_at"):
            _ensure_column(engine, "test_runs", name, f"ALTER TABLE test_runs ADD COLUMN {name} DATETIME NULL")
        with engine.begin() as connection:
            backfill_test_run_actual_times(connection)

    for relationship in WORKFLOW_FOREIGN_KEYS:
        _ensure_foreign_key(engine, *relationship)
