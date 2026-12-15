"""Jenkins credentials and bindings supplement the original job and build history."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class JenkinsConnection(Base):
    __tablename__ = "devops_jenkins_connections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    base_url: Mapped[str] = mapped_column(String(600))
    username: Mapped[str] = mapped_column(String(150))
    api_token_encrypted: Mapped[str] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    connection_status: Mapped[str] = mapped_column(String(32), default="pending")
    version: Mapped[str | None] = mapped_column(String(64))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(String(500))


class JenkinsBinding(Base):
    __tablename__ = "devops_jenkins_bindings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    connection_id: Mapped[int] = mapped_column(BigInteger, index=True)
    project_id: Mapped[int] = mapped_column(BigInteger)
    trigger_mode: Mapped[str] = mapped_column(String(32), default="manual")
    webhook_token_encrypted: Mapped[str | None] = mapped_column(Text)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(String(500))


class JenkinsRun(Base):
    __tablename__ = "devops_jenkins_runs"
    __table_args__ = (Index("ix_jenkins_runs_job_status", "job_id", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger)
    commit_id: Mapped[int | None] = mapped_column(BigInteger)
    branch_name: Mapped[str | None] = mapped_column(String(255))
    dedupe_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    trigger_mode: Mapped[str] = mapped_column(String(32))
    trigger_user: Mapped[str] = mapped_column(String(150))
    queue_id: Mapped[int | None] = mapped_column(BigInteger)
    build_number: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="pending")
    last_error: Mapped[str | None] = mapped_column(String(500))
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
