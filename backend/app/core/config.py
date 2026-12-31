import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


VERSION_FILE = Path(__file__).resolve().parents[2].parent / "VERSION"


def default_release_version() -> str:
    try:
        version = VERSION_FILE.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return ""
    return version if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) else ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "SOAR SDLC API"
    app_env: str = "local"
    app_version: str = ""
    git_commit: str = ""
    secret_key: str = Field(default="change-me-in-production")
    git_platform_encryption_key: str = ""
    integration_encryption_key: str = ""
    access_token_expire_minutes: int = 1440
    ldap_access_token_expire_minutes: int = Field(default=480, ge=1, le=480)
    mcp_external_jwt_secret: str = ""
    mcp_external_jwt_issuer: str = ""
    mcp_external_jwt_audience: str = ""
    mcp_client_secret: str = ""
    database_url: str = "mysql+pymysql://root:root123@localhost:3306/intellective_bio_sdlc?charset=utf8mb4"
    backend_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    slow_api_request_ms: int = 1000

    @model_validator(mode="after")
    def require_release_metadata(self):
        self.app_version = self.app_version.strip()
        if self.app_env == "production" and (not self.app_version or not self.git_commit.strip()):
            raise ValueError("production requires release metadata: APP_VERSION and GIT_COMMIT")
        if not self.app_version:
            self.app_version = default_release_version()
        return self

    @model_validator(mode="after")
    def validate_mcp_auth(self):
        values = (self.mcp_external_jwt_secret, self.mcp_external_jwt_issuer,
                  self.mcp_external_jwt_audience, self.mcp_client_secret)
        if any(values):
            if not all(value.strip() for value in values):
                raise ValueError("MCP token exchange requires Gateway JWT settings and a client secret")
            if min(len(self.mcp_external_jwt_secret.encode()), len(self.mcp_client_secret.encode())) < 32:
                raise ValueError("MCP secrets must be at least 32 bytes")
            if len({self.secret_key, self.mcp_external_jwt_secret, self.mcp_client_secret}) != 3:
                raise ValueError("SDLC and MCP secrets must be distinct")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.backend_cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
