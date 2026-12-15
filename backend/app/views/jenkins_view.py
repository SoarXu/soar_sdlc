from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class JenkinsConnectionCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=150)
    username: str = Field(min_length=1, max_length=150, pattern=r"^[^:\r\n]+$")
    base_url: str = Field(min_length=1, max_length=600)
    api_token: SecretStr = Field(min_length=1, max_length=2000)
    enabled: bool = True


class JenkinsConnectionUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=150)
    username: str | None = Field(default=None, min_length=1, max_length=150, pattern=r"^[^:\r\n]+$")
    base_url: str | None = Field(default=None, min_length=1, max_length=600)
    api_token: SecretStr | None = Field(default=None, min_length=1, max_length=2000)
    enabled: bool | None = None


class JenkinsConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    base_url: str
    username: str
    enabled: bool
    connection_status: str
    version: str | None
    last_verified_at: datetime | None
    last_error: str | None


class JenkinsConnectionList(BaseModel):
    can_manage: bool
    items: list[JenkinsConnectionRead]


class JenkinsRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    queue_id: int | None
    build_number: str | None
    trigger_mode: str
    last_error: str | None


class JenkinsJobSettings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    branch_pattern: str = Field(default="*", min_length=1, max_length=255)
    trigger_mode: Literal["manual", "push", "approved"] = "manual"
    webhook_token: SecretStr | None = Field(default=None, min_length=8, max_length=512)
    enabled: bool = True


class JenkinsJobLink(JenkinsJobSettings):
    job_name: str = Field(min_length=1, max_length=150)
    connection_id: int = Field(gt=0)
    project_id: int = Field(gt=0)
    repository_id: int = Field(gt=0)
