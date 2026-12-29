from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OAuthSettings(Input):
    client_id: str = Field(min_length=1, max_length=255)
    client_secret: SecretStr | None = None
    redirect_uri: str = Field(max_length=600)
    scope: str = Field(default="read:user write:repository", min_length=1, max_length=255,
                       pattern=r"^[a-zA-Z0-9:_. -]+$")


class OAuthCallback(Input):
    code: SecretStr
    state: str = Field(min_length=32, max_length=128)


class HookInstall(Input):
    base_url: str = Field(min_length=1, max_length=600)


class LinkOptions(Input):
    project_id: int = Field(gt=0)
    connection_id: int = Field(gt=0)
    webhook_secret: SecretStr | None = Field(default=None, min_length=8, max_length=512)
    install_hook: HookInstall | None = None


class LinkCreate(LinkOptions):
    repository_id: int | None = Field(default=None, gt=0)
    remote_id: int = Field(gt=0)


class RemoteRepositoryCreate(LinkOptions):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
    organization: str = Field(default="", max_length=148,
                              pattern=r"^([A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*)?$")
    description: str = Field(default="", max_length=255)
    private: bool = True


class MergePolicy(Input):
    require_work_item: bool
    require_code_review: bool
    require_build: bool


class LinkSettings(Input):
    enabled: bool | None = None
    webhook_secret: SecretStr | None = Field(default=None, min_length=8, max_length=512)


class SyncCommits(Input):
    branch: str = Field(min_length=1, max_length=255)
    page: int = Field(default=1, ge=1, le=10000)
    limit: int = Field(default=20, ge=1, le=50)


WorkItemType = Literal["requirement", "task", "bug"]


class WorkItemReference(Input):
    object_type: WorkItemType
    object_id: int = Field(gt=0)


class ReviewSelection(Input):
    commit_ids: list[int] = Field(min_length=1, max_length=100)



class BranchCreate(Input):
    name: str = Field(min_length=1, max_length=255)
    source: str = Field(min_length=1, max_length=255)


class PullCreate(Input):
    head: str = Field(min_length=1, max_length=255)
    base: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(default="", max_length=4000)


class HeadCheck(Input):
    head_sha: str = Field(pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")


class PipelineSettings(Input):
    target_branch: str = Field(min_length=1, max_length=255)
    verify_job_id: int | None = Field(default=None, gt=0)
    package_job_id: int | None = Field(default=None, gt=0)
    cd_job_id: int | None = Field(default=None, gt=0)
    auto_deploy_test: bool = False
    publish_status: bool = False
    enabled: bool = True
