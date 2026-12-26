"""Opt-in DevOps data. Older repositories keep their original ingestion path."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class RepositoryLink(Base):
    __tablename__ = "devops_repository_links"
    __table_args__ = (UniqueConstraint("connection_id", "remote_id", name="uk_repository_link_source"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    project_id: Mapped[int] = mapped_column(BigInteger, index=True)
    connection_id: Mapped[int] = mapped_column(BigInteger)
    remote_id: Mapped[int] = mapped_column(BigInteger)
    full_name: Mapped[str] = mapped_column(String(150))
    secret_encrypted: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    require_work_item: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("1"))
    require_code_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("1"))
    require_build: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("1"))
    hook_id: Mapped[int | None] = mapped_column(BigInteger)
    callback_base_url: Mapped[str | None] = mapped_column(String(600))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[int] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class GitDelivery(Base):
    __tablename__ = "devops_repository_events"
    __table_args__ = (UniqueConstraint("repository_id", "delivery_key", name="uk_repository_event"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger)
    delivery_key: Mapped[str] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(32))
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    payload: Mapped[dict | None] = mapped_column(JSON)
    last_error: Mapped[str | None] = mapped_column(String(500))
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class DeliveryAction(Base):
    __tablename__ = "devops_delivery_actions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(BigInteger, index=True)
    repository_id: Mapped[int | None] = mapped_column(BigInteger)
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class RepositoryPipeline(Base):
    __tablename__ = "devops_repository_pipelines"
    __table_args__ = (UniqueConstraint("repository_id", "target_branch", name="uk_repository_pipeline_branch"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger)
    target_branch: Mapped[str] = mapped_column(String(255))
    verify_job_id: Mapped[int | None] = mapped_column(BigInteger)
    package_job_id: Mapped[int | None] = mapped_column(BigInteger)
    cd_job_id: Mapped[int | None] = mapped_column(BigInteger)
    auto_deploy_test: Mapped[bool] = mapped_column(Boolean, default=False)
    publish_status: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ChangeRequest(Base):
    __tablename__ = "devops_repository_pulls"
    __table_args__ = (UniqueConstraint("repository_id", "number", name="uk_repository_pull"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger)
    number: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(500))
    state: Mapped[str] = mapped_column(String(32))
    head_branch: Mapped[str] = mapped_column(String(255))
    target_branch: Mapped[str] = mapped_column(String(255))
    head_sha: Mapped[str] = mapped_column(String(64))
    merge_sha: Mapped[str | None] = mapped_column(String(64))
    commit_ids: Mapped[list] = mapped_column(JSON)
    links: Mapped[list] = mapped_column(JSON)
    mergeable: Mapped[bool] = mapped_column(Boolean, default=False)
    review_floor: Mapped[int] = mapped_column(BigInteger, default=0)
    published: Mapped[str | None] = mapped_column(String(100))
    last_error: Mapped[str | None] = mapped_column(String(500))
    verify_run_id: Mapped[int | None] = mapped_column(BigInteger)
    package_run_id: Mapped[int | None] = mapped_column(BigInteger)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
