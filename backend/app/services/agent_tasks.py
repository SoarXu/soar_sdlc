"""SDLC automation environments and per-case execution history."""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String, Text

from app.services.agent_policy import Base

ACTIVE = ("queued", "running")


class Node(Base):
    __tablename__ = "automation_nodes"
    id = Column(Integer, primary_key=True)
    project_id = Column(BigInteger, nullable=False, index=True)
    name = Column(String(80), nullable=False)
    target = Column(String(512), nullable=False)
    digest = Column(String(64), unique=True)
    heartbeat = Column(DateTime)


class Task(Base):
    __tablename__ = "automation_tasks"
    id = Column(Integer, primary_key=True)
    batch = Column(String(32), index=True, nullable=False)
    node_id = Column(Integer, index=True, nullable=False)
    project_id = Column(BigInteger, index=True, nullable=False)
    case_id = Column(BigInteger, index=True, nullable=False)
    run_id = Column(BigInteger, index=True)
    member_id = Column(BigInteger)
    actor_id = Column(BigInteger, nullable=False)
    title = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    snapshot = Column(String(64), nullable=False)
    mode = Column(String(10), nullable=False)
    state = Column(String(20), default="queued", index=True)
    progress = Column(Integer, default=0)
    report = Column(JSON)
    created = Column(DateTime, default=datetime.now)
    started = Column(DateTime)
    updated = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    confirmed_by = Column(BigInteger)
    decision = Column(String(12))
    confirmed_at = Column(DateTime)
