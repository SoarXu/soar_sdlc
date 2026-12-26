from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DeliveryEnvironment(Base):
    __tablename__ = "devops_delivery_environments"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uk_delivery_env_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(BigInteger)
    repository_id: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    current_deployment_id: Mapped[int | None] = mapped_column(BigInteger)
    pending_deployment_id: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class DeliveryRelease(Base):
    __tablename__ = "devops_delivery_releases"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uk_delivery_project_version"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(BigInteger)
    repository_id: Mapped[int] = mapped_column(BigInteger)
    iteration_id: Mapped[int | None] = mapped_column(BigInteger)
    component_id: Mapped[int | None] = mapped_column(BigInteger)
    component_name: Mapped[str | None] = mapped_column(String(150))
    build_id: Mapped[int] = mapped_column(BigInteger, index=True)
    commit_id: Mapped[int] = mapped_column(BigInteger)
    commit_sha: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(100))
    artifact: Mapped[str] = mapped_column(String(1000))
    artifact_url: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    artifacts: Mapped[list | None] = mapped_column(JSON)
    notes: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="draft")
    evidence: Mapped[dict | None] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(BigInteger)
    submitted_by: Mapped[int | None] = mapped_column(BigInteger)
    decision_by: Mapped[int | None] = mapped_column(BigInteger)
    decision_remark: Mapped[str | None] = mapped_column(Text)
    decision_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))


class Deployment(Base):
    __tablename__ = "devops_deployment_records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(BigInteger, index=True)
    release_id: Mapped[int] = mapped_column(BigInteger)
    environment_id: Mapped[int] = mapped_column(BigInteger, index=True)
    run_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    previous_id: Mapped[int | None] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(32))
    requested_by: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    snapshot: Mapped[dict] = mapped_column(JSON)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
