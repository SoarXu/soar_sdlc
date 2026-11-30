from sqlalchemy.orm import Session

from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog


def sync_latest_execution(db: Session, test_case: TestCase) -> None:
    """Both execution entry points use the same ordering as history and Bug creation."""
    db.flush()
    latest = (
        db.query(TestCaseExecutionLog)
        .filter(TestCaseExecutionLog.test_case_id == test_case.id)
        .order_by(TestCaseExecutionLog.execute_time.desc(), TestCaseExecutionLog.id.desc())
        .with_for_update()
        .first()
    )
    if latest:
        test_case.last_execute_time = latest.execute_time
        test_case.last_execute_result = latest.result
