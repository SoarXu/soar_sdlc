# Runtime Version Design

## Goal

Let operators distinguish the frontend bundle, running backend, and actual database migration state for release 1.0.0. Local direct-run services work without release metadata; Docker builds receive immutable metadata from the package.

## Sources

- Local frontend and backend each default to `1.0.0`; no VERSION read is required for local startup.
- Repository `VERSION` contains the release number for packaging. The packaging step obtains the source commit and generates `release.env` inside the package. It does not put credentials there.
- Docker Compose passes release values as build args. Both Dockerfiles reject missing release version or commit. The frontend embeds them at build time; the backend image embeds them as environment values. Production must not silently use local defaults.
- The backend reads the actual `alembic_version` row at request time; it does not equate package target revision with database success.

## API and UI

Keep `/api/v1/health` unchanged. Add public, read-only `/api/v1/version` with `app_version`, `git_commit`, `environment`, and `database_revision`. An unavailable database produces a service error rather than a misleading revision. The sidebar displays the frontend's own `v1.0.0`. Its version control opens a compact system-information dialog with frontend and backend versions and actual database revision; a request failure is shown as unavailable, and unequal versions/commits are shown as a mismatch.

## Deployment boundary

New tracked `deployment/` templates assemble a Docker package without modifying the existing untracked `deploy*` directories. Operators keep their credentials in `.env`; generated `release.env` carries only release metadata. Database migrations still run before backend startup on the existing database volume. No database changes are introduced by version reporting.

## Verification

Tests cover local defaults, runtime database revision, API error behavior, frontend display and mismatch, production build-arg enforcement, and generated package metadata. Run backend and frontend suites and a frontend build, then inspect Docker/Compose configuration and Git diff.
