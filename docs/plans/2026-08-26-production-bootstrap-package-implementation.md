# Production Bootstrap Package Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a clean production Docker package that initializes an empty database from a reviewed snapshot of the current project's foundation data without copying old deployment-package data or business records.

**Architecture:** Export only whitelisted foundation records into a versioned JSON snapshot with logical references instead of database IDs. A database preparation command detects a truly empty database, creates the final schema, imports the snapshot, creates code-defined workflow components and a secure admin, and stamps Alembic head; existing databases follow the migration-only path. A deterministic packaging script assembles runtime files from the repository and rejects forbidden files.

**Tech Stack:** Python 3.11, SQLAlchemy, Alembic, PyMySQL, FastAPI, pytest, Docker Compose, Vue 3, PowerShell verification.

---

## Constraints

- Work in the current workspace while preserving unrelated local changes.
- Do not read initialization data from `deploy.tar.gz`, `deploy-a064051.tar.gz`, or their extracted directories.
- Do not commit, push, merge, or create a PR without explicit user approval.
- Use the application database only for read-only snapshot export.
- Use a separate disposable MySQL database for destructive verification.

### Task 1: Define and test the foundation snapshot contract

**Files:**
- Create: `backend/app/bootstrap/__init__.py`
- Create: `backend/app/bootstrap/snapshot.py`
- Create: `backend/tests/test_foundation_snapshot.py`

**Step 1: Write the failing contract tests**

Add tests that construct an in-memory snapshot and assert:

- exactly five allowed template keys are accepted;
- only one scheme named `默认工作流方案` with object types `project`, `requirement`, `task`, and `bug` is accepted;
- `test` schemes and `test.*.legacy` template keys are rejected;
- every definition has unique state refs, a valid initial-state ref, valid transition endpoints, and valid role capability refs;
- unknown top-level keys or missing schema versions are rejected.

Expose the wished-for API:

```python
snapshot = FoundationSnapshot.from_dict(payload)
snapshot.validate()
```

**Step 2: Run the focused test and verify RED**

Run:

```powershell
cd backend
pytest tests/test_foundation_snapshot.py -q
```

Expected: collection fails because `app.bootstrap.snapshot` does not exist.

**Step 3: Implement the minimal validated contract**

Use dataclasses or Pydantic models for a versioned document containing roles, templates, scheme, Bug types, and exception rules. Keep database IDs out of the public schema and define the five allowed template keys and four allowed scheme object types as constants.

**Step 4: Run the focused test and verify GREEN**

Run the same pytest command and require zero failures.

### Task 2: Export the selected current-database configuration

**Files:**
- Create: `backend/scripts/export_foundation_snapshot.py`
- Modify: `backend/tests/test_foundation_snapshot.py`
- Create: `backend/bootstrap_data/foundation.json`

**Step 1: Write failing exporter tests**

Create a test database fixture containing five allowed templates, one allowed scheme with four definitions, one rejected test scheme, and rejected legacy templates. Assert that the exporter:

- exports only the allowlisted records;
- preserves states, transitions, transition-role purposes, graph coordinates, diagram configuration, condition configuration, action configuration, and ordering;
- maps role IDs to role capability keys;
- fails on missing or duplicate required objects;
- never queries or serializes users or business tables.

The exporter API should be:

```python
payload = export_foundation_snapshot(session)
write_snapshot(payload, output_path)
```

**Step 2: Verify RED**

Run the focused exporter tests and confirm failure because the functions are missing.

**Step 3: Implement the read-only exporter**

Query roles and capabilities, the five exact system template keys, the exact enabled default scheme and its four definitions, Bug types, and exception rules. Normalize database relationships into stable logical refs and emit deterministic UTF-8 JSON with sorted keys and a trailing newline.

**Step 4: Verify GREEN**

Run the focused tests and require zero failures.

**Step 5: Export from the current project database**

Run the exporter against `backend/.env` and write `backend/bootstrap_data/foundation.json`. Validate it with `FoundationSnapshot.from_dict(...).validate()` and inspect the diff for any `test`, `legacy`, user, project, requirement, task, Bug, or test-execution content.

### Task 3: Import foundation data and create a secure admin

**Files:**
- Create: `backend/app/bootstrap/foundation.py`
- Modify: `backend/app/services/user_service.py`
- Create: `backend/tests/test_foundation_bootstrap.py`
- Modify: `backend/tests/test_user_service.py`

**Step 1: Write failing bootstrap tests**

Test that importing into an empty schema produces:

- 7 system roles and their capability bindings;
- 5 system templates;
- one enabled default scheme and four scheme workflows;
- 9 Bug types and 10 exception rules;
- 19 code-defined system workflow components;
- no business records.

Test admin behavior:

- missing `ADMIN_INITIAL_PASSWORD` fails before creating the admin;
- a short password fails;
- a valid password creates one active system admin with `must_change_password=True`;
- running the importer again preserves the existing password hash and does not duplicate records.

**Step 2: Verify RED**

Run:

```powershell
cd backend
pytest tests/test_foundation_bootstrap.py tests/test_user_service.py -q
```

Confirm failures correspond to the missing importer and current password-reset behavior.

**Step 3: Implement the importer**

Import in dependency order: roles/capabilities, workflow definitions/states/transitions/transition roles, default scheme, Bug types, exception rules, and code-defined workflow components. Resolve all refs within the transaction and roll back on any validation or integrity failure.

Change default-admin seeding so an existing admin is never reset. Require `ADMIN_INITIAL_PASSWORD` only when the admin must be created, hash it once, and set `is_system_admin=True`, `is_active=True`, and `must_change_password=True`.

**Step 4: Verify GREEN and regression coverage**

Run the focused tests, then all user, role, workflow-template, workflow-component, Bug-type, and exception-rule tests.

### Task 4: Implement empty-database versus existing-database startup

**Files:**
- Create: `backend/app/bootstrap/database.py`
- Create: `backend/scripts/prepare_database.py`
- Create: `backend/tests/test_database_bootstrap_mode.py`
- Create: `deployment/backend/entrypoint.sh`
- Create: `deployment/backend/Dockerfile`

**Step 1: Write failing mode-selection tests**

Cover:

- no application tables and no `alembic_version` selects `fresh`;
- an existing versioned database selects `upgrade`;
- application tables without `alembic_version` select `invalid` and abort instead of stamping over an unknown database;
- fresh preparation creates schema, imports foundation data, and stamps the actual Alembic head;
- a second preparation selects upgrade and does not re-import or modify admin credentials.

**Step 2: Verify RED**

Run `pytest tests/test_database_bootstrap_mode.py -q` and confirm expected missing-module failures.

**Step 3: Implement preparation and entrypoint**

`prepare_database.py` owns all database preparation. In `fresh` mode it calls `Base.metadata.create_all`, imports the snapshot, and uses Alembic's command API to stamp `head`. In `upgrade` mode it calls Alembic upgrade and only invokes non-destructive ensure operations. In `invalid` mode it exits nonzero with an actionable message.

The entrypoint executes preparation and then `exec uvicorn ...`; any preparation failure prevents the API from starting.

**Step 4: Verify GREEN**

Run the focused tests and confirm all three modes behave as specified.

### Task 5: Add deterministic production package assembly

**Files:**
- Create: `deployment/docker-compose.yml`
- Create: `deployment/.env.example`
- Create: `deployment/frontend/Dockerfile`
- Create: `deployment/frontend/nginx.conf`
- Create: `deployment/README.md`
- Create: `scripts/build_production_package.ps1`
- Create: `backend/tests/test_production_package.py`

**Step 1: Write failing package-policy tests**

Test a staged package tree and assert required runtime files exist while these are absent:

```text
.env
__pycache__
*.pyc
.pytest_cache
tests
app/testing
seed_demo_work_items.py
audit_workflow_state_migration.py
node_modules
dist
*.log
deploy.tar.gz
deploy-a064051.tar.gz
```

Also assert the Compose file exposes `ADMIN_INITIAL_PASSWORD`, the backend image uses the new entrypoint, `VERSION` identifies source commit and Alembic head, and `MANIFEST.sha256` covers every packaged file except itself.

**Step 2: Verify RED**

Run `pytest tests/test_production_package.py -q` and confirm the builder/templates are absent.

**Step 3: Implement deployment templates and builder**

The builder creates a new staging directory, copies explicit repository runtime paths, never reads any old deployment directory/archive, removes transient output on failure, writes deterministic version metadata and manifest entries, creates `deploy-<release>.tar.gz`, and writes a companion archive SHA-256 file.

**Step 4: Verify GREEN**

Run the package-policy tests and build the archive once. List archive contents and scan for every forbidden pattern.

### Task 6: Verify on an isolated empty MySQL database

**Files:**
- Modify only if defects are found, following a new RED/GREEN cycle.

**Step 1: Create an isolated disposable database**

Create a uniquely named database using the local MySQL test credentials. Verify the resolved database name is not the application database before any destructive operation.

**Step 2: Run first preparation**

Point `DATABASE_URL` to the disposable database, set a temporary `ADMIN_INITIAL_PASSWORD`, and run `python scripts/prepare_database.py`.

**Step 3: Assert exact database contents**

Verify exact counts for roles, templates, scheme workflows, Bug types, exception rules, components, and admin. Assert zero rows in all business tables and no `test` or legacy workflow records. Verify Alembic reports the current head.

**Step 4: Run second preparation**

Record the admin password hash and representative workflow hashes, run preparation again, and assert the hashes and row counts are unchanged.

**Step 5: Run full project verification**

Run relevant backend tests, the complete backend test suite if environment time permits, frontend tests, frontend production build, `git diff --check`, JSON parsing, archive extraction, manifest verification, and archive SHA-256 verification.

**Step 6: Remove only the verified disposable database**

Resolve and print the exact database name, confirm it matches the unique test prefix and differs from the application database, then drop only that database.

### Task 7: Report delivery status

Report modified files, the exported foundation-data counts, isolated empty-database verification evidence, package path, package SHA-256, and any verification limitations. Then ask the user to choose one of the five required Git delivery options; do not perform Git operations before explicit confirmation.
