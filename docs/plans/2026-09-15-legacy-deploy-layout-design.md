# Legacy Deploy Package Layout Design

The release archive follows `deploy-33a6885.tar.gz`: extracting it into the existing server `deploy/` directory yields `docker-compose.yml`, `.env.example`, `README.md`, `VERSION`, `release.env`, `backend/`, `frontend/`, and an empty `db/` placeholder directly at the extraction root. It contains no `deployment/` directory or actual `.env`.

The tracked `deployment/` directory remains a source of Docker and Compose templates because the local `deploy/` and `deploy-33a6885/` directories are untracked, operator-owned artifacts. The package builder archives the committed frontend/backend source and version, stages the deployment templates into the old layout, injects `release.env`, and creates a root-level tarball without overwriting existing packages. Git commit metadata identifies the application source; packaging template changes remain local until explicitly delivered through Git.

The Compose project name must match the old container's Compose project label so the existing `db_data` volume is reused. The backend starts with `alembic upgrade head`, never invokes the old seed/reset script, and the runbook requires a pre-start database revision check, backup, volume comparison, and review of pending data migrations. The frontend/backend images build with their respective old-style directories as contexts.
