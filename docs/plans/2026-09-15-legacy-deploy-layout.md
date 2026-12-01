# Legacy Deploy Package Layout Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Generate a release tarball with the same extraction-root layout as `deploy-33a6885.tar.gz`.

**Architecture:** Keep committed source in `backend/` and `frontend/` and keep Docker templates in tracked `deployment/`, but stage templates at the archive root and inside their image contexts. The release script uses a committed source snapshot, a separate staging directory, and a root-level archive; no old generated directory is overwritten.

**Tech Stack:** PowerShell, Git archive, tar, Docker Compose, Dockerfiles, Node contract tests.

---

### Task 1: Package Contract

**Files:** `frontend/src/layout/releaseBuild.test.mjs`, `scripts/build_release_package.ps1`

1. Add failing assertions for old-style build contexts and Dockerfile copy paths, root-level package files, and exclusion of `deployment/` in the archive.
2. Run `node src/layout/releaseBuild.test.mjs` in `frontend/`; confirm the old script/templates fail the assertions.
3. Update staging in the package script to archive committed app source and copy current deployment templates into `backend/`, `frontend/`, and the package root. Validate `VERSION`, generate root `release.env`, create empty `db/`, and run `tar -czf ... -C $target .`.
4. Run the focused Node test and generate a unique `deploy-<commit>.tar.gz` without touching old files.

### Task 2: Image Contexts And Runbook

**Files:** `deployment/docker-compose.yml`, `deployment/backend/Dockerfile`, `deployment/frontend/Dockerfile`, `deployment/README.md`, `deployment/backend/.dockerignore`, `deployment/frontend/.dockerignore`

1. Test the contexts and Dockerfile commands in the package contract before changing templates.
2. Use `./backend` and `./frontend` build contexts; change COPY instructions to context-local paths. Keep release metadata build arguments and no seed/reset command.
3. Document the exact old `deploy/` directory upgrade, preservation of `.env` and the Compose project/volume, server Alembic revision preflight, backup, pending data migration review, and version-only runtime check.
4. Parse Compose YAML and run `npm test`; do not run production migration.

### Task 3: Verification And Delivery

1. Inspect tar listing: root-level Compose, frontend/backend, version, release metadata, empty `db/`, no `deployment/` or real `.env`.
2. Check `release.env` against source commit and `VERSION`; verify checksum and a release frontend build.
3. Run `git diff --check`, inspect Git status, and request delivery choice. Do not commit or push before user confirmation.
