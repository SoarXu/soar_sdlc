from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.views.jenkins_view import JenkinsRunRead


GitPlatformProvider = Literal["gitea", "gitlab", "github"]


class DevopsGitPlatformConnectionCreate(BaseModel):
    name: str
    provider: GitPlatformProvider
    base_url: str
    access_token: str
    enabled: int = 1


class DevopsGitPlatformConnectionUpdate(BaseModel):
    name: str | None = None
    provider: GitPlatformProvider | None = None
    base_url: str | None = None
    access_token: str | None = None
    enabled: int | None = None


class DevopsGitPlatformConnectionRead(BaseModel):
    id: int
    name: str
    provider: GitPlatformProvider
    base_url: str
    enabled: int
    has_access_token: bool
    authenticated_username: str | None = None
    connection_status: str
    last_verified_at: datetime | None = None
    last_error: str | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None


class DevopsRepositoryBase(BaseModel):
    provider: str = "gitlab"
    name: str
    repository_url: str | None = None
    external_project_id: str | None = None
    default_branch: str | None = None
    access_token_encrypted: str | None = None
    enabled: int = 1


class DevopsRepositoryCreate(DevopsRepositoryBase):
    pass


class DevopsRepositoryUpdate(BaseModel):
    provider: str | None = None
    name: str | None = None
    repository_url: str | None = None
    external_project_id: str | None = None
    default_branch: str | None = None
    access_token_encrypted: str | None = None
    enabled: int | None = None


class DevopsRepositoryRead(DevopsRepositoryBase):
    model_config = ConfigDict(from_attributes=True)
    access_token_encrypted: str | None = Field(default=None, exclude=True)

    id: int
    create_time: datetime | None = None
    update_time: datetime | None = None


class DevopsJenkinsJobBase(BaseModel):
    job_name: str
    jenkins_url: str | None = None
    repository_id: int | None = None
    branch_pattern: str | None = None
    enabled: int = 1


class DevopsJenkinsJobRead(DevopsJenkinsJobBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    connection_id: int | None = None
    connection_name: str | None = None
    project_id: int | None = None
    trigger_mode: str = "manual"
    has_webhook_token: bool = False
    is_deployment: bool = False
    is_pipeline: bool = False
    last_synced_at: datetime | None = None
    last_error: str | None = None
    last_run: JenkinsRunRead | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None


class DevopsCommitIngest(BaseModel):
    provider: str = "gitlab"
    repository_id: int | None = None
    external_project_id: str | None = None
    commit_sha: str
    short_sha: str | None = None
    branch_name: str | None = None
    title: str | None = None
    message: str | None = None
    author_name: str | None = None
    author_email: str | None = None
    committed_at: datetime | None = None
    web_url: str | None = None
    diff_text: str | None = None
    diff_json: Any | None = None
    raw_payload: Any | None = None


class GitlabWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")


class DevopsCommitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    repository_id: int | None = None
    external_project_id: str | None = None
    commit_sha: str
    short_sha: str | None = None
    branch_name: str | None = None
    title: str | None = None
    message: str | None = None
    author_name: str | None = None
    author_email: str | None = None
    committed_at: datetime | None = None
    web_url: str | None = None
    review_status: str
    reviewer_id: int | None = None
    review_time: datetime | None = None
    review_remark: str | None = None
    create_time: datetime | None = None


class CommitMergeInfo(BaseModel):
    number: int
    title: str
    head_branch: str
    target_branch: str
    merged_by: str | None = None


class DevopsCommitSummary(DevopsCommitRead):
    committer_name: str | None = None
    parent_shas: list[str] | None = None
    merge_info: CommitMergeInfo | None = None
    project_id: int | None = None
    has_diff: bool = False
    links: list[dict[str, Any]] = Field(default_factory=list)
    build_status: str | None = None


class DevopsCommitDetail(DevopsCommitSummary):
    diff_text: str | None = None
    diff_json: Any | None = None


class DevopsReviewTaskRead(BaseModel):
    id: int
    commit_id: int
    title: str
    owner_id: int | None = None
    status: str
    create_time: datetime | None = None
    finish_time: datetime | None = None
    commit: DevopsCommitRead | None = None
    links: list[dict[str, Any]] = []


class DevopsReviewRequest(BaseModel):
    reviewer_id: int | None = None
    remark: str | None = None


class WorkItemReviewDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    remark: str | None = None
    expected_commit_id: int | None = None


class WorkItemReviewRoundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    object_type: str
    object_id: int
    latest_commit_id: int | None = None
    reviewer_id: int | None = None
    status: str
    decision_by_id: int | None = None
    decision_at: datetime | None = None
    remark: str | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None


class ReviewCommitDiff(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    commit_sha: str
    short_sha: str | None = None
    title: str | None = None
    diff_text: str | None = None
    diff_json: Any | None = None


class WorkItemReviewContextRead(BaseModel):
    review_round: WorkItemReviewRoundRead
    commit: DevopsCommitRead | None = None
    commits: list[ReviewCommitDiff] = Field(default_factory=list)
    diff_text: str | None = None
    diff_json: Any | None = None
    has_diff: bool


class DevopsJenkinsBuildBase(BaseModel):
    job_id: int | None = None
    job_name: str
    build_number: str
    build_url: str | None = None
    branch_name: str | None = None
    commit_sha: str | None = None
    status: str = "running"
    trigger_user: str | None = None
    duration_seconds: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DevopsJenkinsBuildCreate(DevopsJenkinsBuildBase):
    raw_payload: Any | None = None


class DevopsJenkinsBuildRead(DevopsJenkinsBuildBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    commit_id: int | None = None
    project_id: int | None = None
    console_url: str | None = None
    test_total: int | None = None
    test_failed: int | None = None
    artifacts: list[dict[str, str]] = Field(default_factory=list)
    create_time: datetime | None = None
    update_time: datetime | None = None


class JenkinsWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
