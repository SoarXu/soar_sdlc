from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, JSON, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class TestCaseExecutionLog(Base):
    __tablename__ = "test_case_execution_log"
    __table_args__ = (Index("ix_test_case_execution_log_case_time", "test_case_id", "execute_time", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    test_case_id: Mapped[int] = mapped_column(BigInteger)
    test_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    test_run_case_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    executor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    execute_time: Mapped[datetime] = mapped_column(DateTime)
    result: Mapped[str] = mapped_column(String(32))
    steps_result_json: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))
