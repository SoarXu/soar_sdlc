# Runtime Version Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Show independently sourced frontend/backend release versions and the running database revision for local and Docker deployments.

**Architecture:** Local code defaults to 1.0.0; Docker builds require package-generated build args from a tracked VERSION. A backend endpoint reads the actual Alembic row, while a compact sidebar dialog compares independently embedded frontend metadata with the backend response.

**Tech Stack:** FastAPI, SQLAlchemy, Vue 3, Vite, Element Plus, Docker Compose, PowerShell, pytest, Node tests.

---

### Task 1: Backend runtime contract

**Files:** `backend/app/core/config.py`, `backend/app/controllers/health_controller.py`, `backend/tests/test_health.py`

1. Write failing tests for local `1.0.0`, production metadata validation, the actual `alembic_version` response, and database errors.
2. Run `python -m pytest tests/test_health.py -q` with an isolated `TEST_DATABASE_URL`; confirm expected failures.
3. Add build metadata settings and a read-only `/version` route. Keep `/health` unchanged.
4. Re-run the focused tests and verify green.

### Task 2: Frontend metadata and display

**Files:** `frontend/vite.config.js`, `frontend/src/layout/MainLayout.vue`, `frontend/src/api/version.js`, `frontend/src/utils/versionStatus.js`, focused Node tests.

1. Write failing tests for local default, production build-arg requirement, sidebar label, dialog, unavailable backend, and mismatch.
2. Run focused Node tests and confirm expected failures.
3. Embed build metadata via Vite define and render a compact sidebar version control with a status dialog.
4. Re-run focused tests and build.

### Task 3: Docker package metadata

**Files:** `VERSION`, `deployment/docker-compose.yml`, `deployment/backend/Dockerfile`, `deployment/frontend/Dockerfile`, `deployment/README.md`, `scripts/build_release_package.ps1`, package tests.

1. Write a failing package contract test for version and commit generation, Docker build args, and omission of credentials.
2. Run focused tests to confirm red.
3. Add package templates and a deterministic staging script using tracked release number and Git commit; do not touch old deployment directories.
4. Verify generated package metadata, frontend tests/build, backend tests, and `git diff --check`.

No commits or pushes are performed until the user chooses a delivery option.
