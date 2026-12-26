from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DevopsGitPlatformConnection(Base):
    __tablename__ = "devops_git_platform_connections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    provider: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(String(1000))
    access_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    authenticated_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    connection_status: Mapped[str] = mapped_column(String(32), default="pending")
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    delete_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GitOAuthConfig(Base):
    __tablename__ = "devops_git_oauth_configs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    client_id: Mapped[str] = mapped_column(String(255))
    secret_encrypted: Mapped[str] = mapped_column(Text)
    redirect_uri: Mapped[str] = mapped_column(String(600))
    scope: Mapped[str] = mapped_column(String(255))


class GitOAuthState(Base):
    __tablename__ = "devops_git_oauth_states"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    connection_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[int] = mapped_column(BigInteger)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    verifier: Mapped[str] = mapped_column(Text)
    expires: Mapped[int] = mapped_column(BigInteger)


class GitAccount(Base):
    __tablename__ = "devops_git_accounts"

    __table_args__ = (UniqueConstraint("user_id", "connection_id", name="uk_git_account_user_platform"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    connection_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str] = mapped_column(String(255))
    token_encrypted: Mapped[str] = mapped_column(Text)
    verified: Mapped[bool] = mapped_column(Boolean)


class DevopsRepository(Base):
    __tablename__ = "devops_repositories"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="gitlab")
    name: Mapped[str] = mapped_column(String(150))
    repository_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    external_project_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    default_branch: Mapped[str | None] = mapped_column(String(128), nullable=True)
    access_token_encrypted: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    delete_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DevopsJenkinsJob(Base):
    __tablename__ = "devops_jenkins_jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_name: Mapped[str] = mapped_column(String(150))
    jenkins_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    repository_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    branch_pattern: Mapped[str | None] = mapped_column(String(255), nullable=True)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    delete_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DevopsCommit(Base):
    __tablename__ = "devops_commits"
    __table_args__ = (UniqueConstraint("provider", "repository_id", "commit_sha", name="uk_devops_commit_repo_sha"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="gitlab")
    repository_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    external_project_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    commit_sha: Mapped[str] = mapped_column(String(128))
    short_sha: Mapped[str | None] = mapped_column(String(32), nullable=True)
    branch_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    author_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    committer_name: Mapped[str | None] = mapped_column(String(150))
    parent_shas: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))
    merge_info: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    committed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    web_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    diff_text: Mapped[str | None] = mapped_column(Text().with_variant(MEDIUMTEXT, "mysql"), nullable=True)
    diff_json: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    raw_payload: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="pending")
    is_merge_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    review_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    delete_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DevopsCommitLink(Base):
    __tablename__ = "devops_commit_links"
    __table_args__ = (UniqueConstraint("commit_id", "object_type", "object_id", name="uk_devops_commit_link"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    commit_id: Mapped[int] = mapped_column(BigInteger)
    object_type: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[int] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class DevopsCodeReviewTask(Base):
    __tablename__ = "devops_code_review_tasks"
    __table_args__ = (UniqueConstraint("commit_id", name="uk_devops_review_commit"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    commit_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(500))
    owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
    finish_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WorkItemReviewRound(Base):
    __tablename__ = "work_item_review_rounds"
    __table_args__ = (
        UniqueConstraint("object_type", "object_id", "active_key", name="uk_work_item_review_round_active"),
        Index("ix_work_item_review_round_reviewer_status", "reviewer_id", "status"),
        Index("ix_work_item_review_round_object_status", "object_type", "object_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    latest_commit_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    active_key: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision_by_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    decision_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )


class WorkItemReviewCommit(Base):
    __tablename__ = "work_item_review_commits"
    __table_args__ = (
        UniqueConstraint("review_round_id", "commit_id", name="uk_work_item_review_commit"),
        Index("ix_work_item_review_commit_round", "review_round_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    review_round_id: Mapped[int] = mapped_column(BigInteger)
    commit_id: Mapped[int] = mapped_column(BigInteger)
    sort_order: Mapped[int] = mapped_column(Integer)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class DevopsJenkinsBuild(Base):
    __tablename__ = "devops_jenkins_builds"
    __table_args__ = (UniqueConstraint("job_id", "build_number", name="uk_devops_jenkins_build"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    job_name: Mapped[str] = mapped_column(String(150))
    build_number: Mapped[str] = mapped_column(String(64))
    build_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    branch_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(128), nullable=True)
    commit_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="running")
    trigger_user: Mapped[str | None] = mapped_column(String(150), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    raw_payload: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
    update_time: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=text("CURRENT_TIMESTAMP"),
        server_onupdate=text("CURRENT_TIMESTAMP"),
    )
