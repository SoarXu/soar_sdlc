import logging
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import config
from app.core.config import Settings, settings
from app.db.session import get_db


def test_health_endpoint_returns_ok(client: TestClient):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_version_endpoint_reports_only_runtime_version_without_database(client: TestClient):
    def unavailable_db():
        raise HTTPException(status_code=503, detail="test database unavailable")

    client.app.dependency_overrides[get_db] = unavailable_db
    try:
        response = client.get("/api/v1/version")
        assert response.status_code == 200
        assert response.json() == {"app_version": settings.app_version, "environment": "local"}
    finally:
        client.app.dependency_overrides.pop(get_db, None)


def test_local_version_comes_from_repository_version_file(monkeypatch):
    monkeypatch.delenv("APP_VERSION", raising=False)
    expected = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()
    assert Settings(_env_file=None, app_env="local").app_version == expected
    monkeypatch.setenv("APP_VERSION", " 2.1.5 ")
    assert Settings(_env_file=None, app_env="local").app_version == "2.1.5"


@pytest.mark.parametrize("contents", [None, " ", "broken"])
def test_missing_or_invalid_local_version_never_reports_a_release(tmp_path, monkeypatch, contents):
    version_file = tmp_path / "VERSION"
    if contents is not None:
        version_file.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(config, "VERSION_FILE", version_file)
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert Settings(_env_file=None, app_env="local").app_version == ""


def test_production_settings_require_release_build_metadata(monkeypatch):
    monkeypatch.delenv("APP_VERSION", raising=False)
    with pytest.raises(ValueError, match="release metadata"):
        Settings(_env_file=None, app_env="production", app_version="2.1.5", git_commit="")
    with pytest.raises(ValueError, match="release metadata"):
        Settings(_env_file=None, app_env="production", git_commit="a" * 40)
    assert Settings(_env_file=None, app_env="production", app_version="2.1.5", git_commit="a" * 40).app_version == "2.1.5"


def test_slow_api_warning_contains_only_sanitized_metrics(client: TestClient, caplog, monkeypatch):
    assert hasattr(settings, "slow_api_request_ms"), "slow_api_request_ms setting is required"
    monkeypatch.setattr(settings, "slow_api_request_ms", 0)
    caplog.set_level(logging.WARNING)

    response = client.get("/api/v1/projects")

    assert response.status_code == 200
    records = [record for record in caplog.records if record.getMessage() == "slow_api_request"]
    assert records
    record = records[-1]
    assert record.method == "GET"
    assert record.path == "/api/v1/projects"
    assert record.status_code == 200
    assert record.query_count > 0
    assert record.database_time_ms >= 0
    assert "SELECT" not in record.getMessage()
