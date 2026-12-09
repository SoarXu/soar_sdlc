from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.auth_dependencies import get_current_user, get_optional_current_user
from app.db.session import get_db
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.project_permission_service import (
    ensure_test_case_execute_permission,
    ensure_test_case_manage_permission,
    ensure_project_view_permission,
)
from app.services.bug_service import create_bug_from_test_run_case
from app.services.test_run_service import (
    create_test_run,
    delete_test_run,
    get_test_run_detail,
    list_test_run_cases,
    list_test_runs,
    select_test_cases,
    update_test_run,
    update_test_run_case,
    complete_test_run,
    reopen_test_run,
    start_test_run_execution_session,
    finish_test_run_execution_session,
)
from app.views.bug_view import BugFromTestRunCaseRequest, BugRead
from app.views.test_run_view import (
    SelectTestCasesRequest,
    TestRunCaseRead,
    TestRunCaseUpdate,
    TestRunCreate,
    TestRunDetailRead,
    TestRunRead,
    TestRunUpdate,
    TestRunCompleteRequest,
    TestRunExecutionSessionRead,
)


router = APIRouter()


@router.get("/test-runs", response_model=list[TestRunRead])
def get_test_runs(db: Session = Depends(get_db), current_user: User | None = Depends(get_optional_current_user)):
    return list_test_runs(db, current_user)


@router.get("/test-runs/{test_run_id}", response_model=TestRunDetailRead)
def get_test_run(
    test_run_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    return get_test_run_detail(db, test_run_id, current_user)


@router.post("/test-runs", response_model=TestRunRead)
def post_test_run(
    payload: TestRunCreate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    ensure_test_case_manage_permission(db, payload.project_id, current_user)
    return create_test_run(db, payload, actor_id=current_user.id if current_user else None)


@router.patch("/test-runs/{test_run_id}", response_model=TestRunRead)
def patch_test_run(
    test_run_id: int,
    payload: TestRunUpdate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_manage_permission(db, test_run.project_id, current_user)
    if payload.project_id and payload.project_id != test_run.project_id:
        ensure_test_case_manage_permission(db, payload.project_id, current_user)
    return update_test_run(db, test_run_id, payload)


@router.delete("/test-runs/{test_run_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_test_run(
    test_run_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_manage_permission(db, test_run.project_id, current_user)
    delete_test_run(db, test_run_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/test-runs/{test_run_id}/complete", response_model=TestRunRead)
def complete_run(
    test_run_id: int, payload: TestRunCompleteRequest,
    db: Session = Depends(get_db), current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_manage_permission(db, test_run.project_id, current_user)
    return complete_test_run(db, test_run_id, payload, current_user.id)


@router.post("/test-runs/{test_run_id}/reopen", response_model=TestRunRead)
def reopen_run(
    test_run_id: int,
    db: Session = Depends(get_db), current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_manage_permission(db, test_run.project_id, current_user)
    return reopen_test_run(db, test_run_id, current_user.id)


@router.post("/test-runs/{test_run_id}/cases", response_model=list[TestRunCaseRead])
def select_cases(
    test_run_id: int,
    payload: SelectTestCasesRequest,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_manage_permission(db, test_run.project_id, current_user)
    return select_test_cases(db, test_run_id, payload)


@router.post("/test-runs/{test_run_id}/execution-sessions", response_model=TestRunExecutionSessionRead)
def start_execution_session(
    test_run_id: int, db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_execute_permission(db, test_run.project_id, current_user)
    return start_test_run_execution_session(db, test_run_id, current_user.id)


@router.post("/test-runs/{test_run_id}/execution-sessions/{session_id}/finish", response_model=TestRunExecutionSessionRead)
def finish_execution_session(
    test_run_id: int, session_id: int, db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run(db, test_run_id)
    ensure_test_case_execute_permission(db, test_run.project_id, current_user)
    return finish_test_run_execution_session(db, test_run_id, session_id, current_user.id)


@router.patch("/test-run-cases/{run_case_id}", response_model=TestRunCaseRead)
def patch_test_run_case(
    run_case_id: int,
    payload: TestRunCaseUpdate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run_for_case(db, run_case_id)
    ensure_test_case_execute_permission(db, test_run.project_id, current_user)
    if current_user and payload.tester_id is None:
        payload.tester_id = current_user.id
    return update_test_run_case(db, run_case_id, payload, actor_id=current_user.id if current_user else None)


@router.get("/test-run-cases", response_model=list[TestRunCaseRead])
def get_test_run_cases(
    test_run_id: int | None = Query(None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_test_run_cases(db, current_user, test_run_id=test_run_id)


@router.post("/test-run-cases/{run_case_id}/bugs", response_model=BugRead)
def post_bug_from_test_run_case(
    run_case_id: int,
    payload: BugFromTestRunCaseRequest,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    test_run = _get_test_run_for_case(db, run_case_id)
    ensure_test_case_execute_permission(db, test_run.project_id, current_user)
    if current_user and payload.proposer is None:
        payload.proposer = (current_user.full_name or current_user.username).strip()
    return create_bug_from_test_run_case(
        db,
        run_case_id,
        payload,
        actor_id=current_user.id if current_user else None,
    )


def _get_test_run(db: Session, test_run_id: int) -> TestRun:
    test_run = db.query(TestRun).filter(TestRun.id == test_run_id, TestRun.deleted == 0).first()
    if not test_run:
        from fastapi import HTTPException

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run not found")
    return test_run


def _get_test_run_for_case(db: Session, run_case_id: int) -> TestRun:
    run_case = db.query(TestRunCase).filter(TestRunCase.id == run_case_id).first()
    if not run_case:
        from fastapi import HTTPException

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run case not found")
    return _get_test_run(db, run_case.test_run_id)
