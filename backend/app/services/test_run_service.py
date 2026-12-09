from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.core.test_case_execution import calculate_execution_result, test_run_execution_steps

from app.models.iteration import Iteration
from app.models.audit_log import AuditLog
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog
from app.models.project_member import ProjectMember
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.lifecycle_service import iteration_lifecycle_phase, project_lifecycle_phase
from app.services.iteration_service import (
    ensure_iteration_mutable,
    iteration_scoped_project_ids,
    lock_iterations_for_mutation,
)
from app.services.project_team_service import default_test_run_owner_id
from app.services.project_permission_service import can_manage_test_case, ensure_project_view_permission, visible_project_ids
from app.services.task_service import linked_task_summaries
from app.services.test_case_execution_service import sync_latest_execution
from app.views.test_run_view import (
    SelectTestCasesRequest, TestRunCaseUpdate, TestRunCreate, TestRunDetailRead,
    TestRunSelectedCaseRead, TestRunUpdate, TestRunCompleteRequest, TestRunLifecycleEventRead,
    TestRunExecutionSessionRead,
)


TEST_RUN_LOCK_RETRY_LIMIT = 3


def list_test_runs(db: Session, actor) -> list[TestRun]:
    test_runs = db.query(TestRun).filter(
        TestRun.deleted == 0, TestRun.project_id.in_(visible_project_ids(db, actor))
    ).order_by(TestRun.id.desc()).all()
    for test_run in test_runs:
        test_run.linked_tasks = linked_task_summaries(db, "test_run", test_run.id)
    return test_runs


def get_test_run_detail(db: Session, test_run_id: int, actor) -> TestRunDetailRead:
    test_run = _get_active_test_run(db, test_run_id)
    ensure_project_view_permission(db, test_run.project_id, actor)
    rows = (
        db.query(TestRunCase, TestCase)
        .outerjoin(TestCase, and_(
            TestCase.id == TestRunCase.test_case_id,
            TestCase.project_id == test_run.project_id,
            TestCase.deleted == 0,
        ))
        .filter(TestRunCase.test_run_id == test_run.id)
        .order_by(TestRunCase.id.desc())
        .all()
    )
    user_ids = {record.tester_id for record, _ in rows if record.tester_id is not None}
    if test_run.test_owner_id is not None:
        user_ids.add(test_run.test_owner_id)
    names = {
        user.id: user.full_name or user.username
        for user in db.query(User).filter(User.id.in_(user_ids), User.deleted == 0).all()
    } if user_ids else {}
    cases = [TestRunSelectedCaseRead.model_validate(record).model_copy(update={
        "title": case.title if case else None,
        "case_type": case.case_type if case else None,
        "tester_name": names.get(record.tester_id),
        "test_case_available": case is not None,
    }) for record, case in rows]
    events = db.query(AuditLog, User).outerjoin(User, User.id == AuditLog.actor_id).filter(
        AuditLog.object_type == "test_run", AuditLog.object_id == test_run.id,
        AuditLog.action.in_(("start", "complete", "reopen", "execution")),
    ).order_by(AuditLog.id.desc()).all()
    return TestRunDetailRead.model_validate(test_run).model_copy(update={
        "can_manage": can_manage_test_case(db, test_run.project_id, actor),
        "project_name": db.query(Project.name).filter(Project.id == test_run.project_id, Project.deleted == 0).scalar(),
        "iteration_name": db.query(Iteration.name).filter(Iteration.id == test_run.iteration_id, Iteration.deleted == 0).scalar() if test_run.iteration_id else None,
        "test_owner_name": names.get(test_run.test_owner_id),
        "cases": cases,
        "result_summary": _result_summary(rows),
        "lifecycle_history": [TestRunLifecycleEventRead(**{
            "id": event.id, "action": event.action, "create_time": event.create_time,
            "actor_name": (user.full_name or user.username) if user else None,
            "reason": (event.after_data or {}).get("reason"),
            "result_summary": (event.after_data or {}).get("result_summary"),
        }) for event, user in events],
    })


def create_test_run(db: Session, payload: TestRunCreate, actor_id: int | None = None) -> TestRun:
    data = payload.model_dump()
    _ensure_test_run_iteration_mutable_and_in_scope(
        db,
        iteration_project_ids={data.get("iteration_id"): data["project_id"]},
    )
    data["creator_id"] = actor_id
    data["lifecycle_phase"] = (
        iteration_lifecycle_phase(db, data.get("iteration_id"))
        or project_lifecycle_phase(db, data.get("project_id"))
    )
    if data.get("test_owner_id") is not None:
        _ensure_test_run_owner_member(db, data["project_id"], data["test_owner_id"])
    else:
        default_owner_id = default_test_run_owner_id(db, data["project_id"])
        data["test_owner_id"] = default_owner_id if _is_active_project_member(db, data["project_id"], default_owner_id) else None
    test_run = TestRun(**data)
    db.add(test_run)
    db.commit()
    db.refresh(test_run)
    return test_run


def update_test_run(db: Session, test_run_id: int, payload: TestRunUpdate) -> TestRun:
    data = payload.model_dump(exclude_unset=True)
    if "status" in data:
        raise HTTPException(status_code=422, detail="测试单状态不能通过编辑修改")
    target_iteration_id = data.get("iteration_id")
    test_run, locked_iterations = _lock_stable_test_run(
        db,
        test_run_id,
        target_iteration_id=target_iteration_id,
    )
    target_iteration_id = target_iteration_id if "iteration_id" in data else test_run.iteration_id
    _ensure_locked_test_run_iterations_mutable_and_in_scope(
        db,
        test_run,
        locked_iterations,
        target_iteration_id=target_iteration_id,
        target_project_id=data.get("project_id", test_run.project_id),
    )
    if test_run.status == "finished" and (
        target_iteration_id != test_run.iteration_id or data.get("project_id", test_run.project_id) != test_run.project_id
    ):
        _ensure_run_open(test_run)
    target_project_id = data.get("project_id", test_run.project_id)
    target_owner_id = data.get("test_owner_id", test_run.test_owner_id)
    if target_project_id != test_run.project_id or target_owner_id != test_run.test_owner_id:
        _ensure_test_run_owner_member(db, target_project_id, target_owner_id)
    for field, value in data.items():
        setattr(test_run, field, value)
    if "iteration_id" in data:
        test_run.lifecycle_phase = (
            iteration_lifecycle_phase(db, target_iteration_id)
            or project_lifecycle_phase(db, test_run.project_id)
        )
    db.commit()
    db.refresh(test_run)
    return test_run


def _is_active_project_member(db: Session, project_id: int, user_id: int | None) -> bool:
    if user_id is None:
        return False
    return db.query(ProjectMember.id).join(User, User.id == ProjectMember.user_id).filter(
        ProjectMember.project_id == project_id, ProjectMember.user_id == user_id,
        User.deleted == 0, User.is_active.is_(True),
    ).first() is not None


def _ensure_test_run_owner_member(db: Session, project_id: int, owner_id: int | None) -> None:
    if owner_id is not None and not _is_active_project_member(db, project_id, owner_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={
            "code": "TEST_RUN_OWNER_NOT_PROJECT_MEMBER", "message": "测试负责人必须是当前项目的有效成员",
        })


def delete_test_run(db: Session, test_run_id: int) -> None:
    test_run, locked_iterations = _lock_stable_test_run(db, test_run_id)
    _ensure_locked_test_run_iterations_mutable_and_in_scope(
        db,
        test_run,
        locked_iterations,
        target_iteration_id=test_run.iteration_id,
        target_project_id=test_run.project_id,
    )
    test_run.deleted = 1
    test_run.delete_time = datetime.now()
    db.commit()


def select_test_cases(db: Session, test_run_id: int, payload: SelectTestCasesRequest) -> list[TestRunCase]:
    test_run = _locked_mutable_test_run(db, test_run_id)
    if payload.tester_id is not None:
        member = (
            db.query(ProjectMember.id)
            .join(User, User.id == ProjectMember.user_id)
            .filter(ProjectMember.project_id == test_run.project_id, ProjectMember.user_id == payload.tester_id,
                    User.deleted == 0, User.is_active.is_(True))
            .first()
        )
        if member is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={
                "code": "TEST_RUN_TESTER_NOT_PROJECT_MEMBER", "message": "执行人必须是当前项目的有效成员",
            })
    requested_case_ids = set(payload.test_case_ids)
    test_cases = (
        db.query(TestCase)
        .filter(TestCase.id.in_(requested_case_ids), TestCase.deleted == 0)
        .with_for_update()
        .all()
    )
    if len(test_cases) != len(requested_case_ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test case not found")
    if any(test_case.project_id != test_run.project_id for test_case in test_cases):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Test case project does not match test run")
    if test_run.iteration_id is not None and any(
        test_case.project_id not in iteration_scoped_project_ids(db, test_run.iteration_id)
        for test_case in test_cases
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Test case is outside iteration scope")
    selected = []
    for test_case_id in payload.test_case_ids:
        existing = (
            db.query(TestRunCase)
            .filter(TestRunCase.test_run_id == test_run_id, TestRunCase.test_case_id == test_case_id)
            .first()
        )
        if existing:
            selected.append(existing)
            continue
        run_case = TestRunCase(test_run_id=test_run_id, test_case_id=test_case_id, tester_id=payload.tester_id)
        db.add(run_case)
        selected.append(run_case)
    db.commit()
    for item in selected:
        db.refresh(item)
    return selected


def update_test_run_case(db: Session, run_case_id: int, payload: TestRunCaseUpdate, actor_id: int | None = None) -> TestRunCase:
    run_case = _get_test_run_case(db, run_case_id)
    test_run = _locked_mutable_test_run(db, run_case.test_run_id)
    run_case = db.query(TestRunCase).filter(TestRunCase.id == run_case_id).with_for_update().populate_existing().one()
    data = payload.model_dump(exclude_unset=True)
    steps_result = data.pop("steps_result_json", None)
    execution_session_id = data.pop("execution_session_id", None)
    if steps_result is not None:
        data["result"] = calculate_execution_result(steps_result)
        data["remark"] = "\n".join(str(row.get("actual") or "") for row in steps_result if row.get("actual"))
    is_execution = data.get("result") in {"passed", "failed", "blocked", "ignored"}
    execution_session = None
    if execution_session_id is not None:
        execution_session = _execution_session(db, test_run.id, execution_session_id, actor_id)
        if execution_session.after_data["ended"] or run_case.id not in execution_session.after_data["case_ids"]:
            raise HTTPException(status_code=409, detail="本轮执行已结束或用例不在本轮范围内")
        if not is_execution:
            raise HTTPException(status_code=422, detail="本轮执行必须提交有效的执行结果")
    test_case = None
    if is_execution:
        test_case = db.query(TestCase).filter(TestCase.id == run_case.test_case_id, TestCase.deleted == 0).with_for_update().populate_existing().first()
        if not test_case:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test case not found")
        if test_case.project_id != test_run.project_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Test case project does not match test run")
        data["execute_time"] = data.get("execute_time") or datetime.now()
    elif data.get("result") == "not_run":
        data["execute_time"] = None
    for field, value in data.items():
        setattr(run_case, field, value)
    if is_execution:
        if test_run.status == "planning":
            _record_lifecycle(db, test_run, "start", "running", actor_id)
        elif test_run.actual_started_at is None:
            # Legacy running runs may have no reliable start audit to recover.
            test_run.actual_started_at = datetime.now().replace(microsecond=0)
        db.add(TestCaseExecutionLog(
            test_case_id=test_case.id, test_run_id=test_run.id, test_run_case_id=run_case.id,
            executor_id=run_case.tester_id, execute_time=run_case.execute_time, result=run_case.result,
            steps_result_json=steps_result if steps_result is not None else test_run_execution_steps(
                test_case.steps_content, test_case.steps_json, test_case.expected_result, run_case.result, run_case.remark,
            ),
        ))
        sync_latest_execution(db, test_case)
        if execution_session is not None:
            snapshot = dict(execution_session.after_data)
            results = {**snapshot["results"], str(run_case.id): run_case.result}
            execution_session.after_data = {
                **snapshot, "results": results,
                "result_summary": _execution_round_summary(snapshot["case_ids"], results),
            }
    db.commit()
    db.refresh(run_case)
    return run_case


def _execution_round_summary(case_ids, results) -> dict[str, int]:
    summary = {key: 0 for key in ("total", "passed", "failed", "blocked", "ignored", "not_run")}
    summary["total"] = len(case_ids)
    for case_id in case_ids:
        summary[results.get(str(case_id), "not_run")] += 1
    return summary


def _execution_session(db, test_run_id, session_id, actor_id):
    session = db.query(AuditLog).filter(
        AuditLog.id == session_id, AuditLog.object_type == "test_run",
        AuditLog.object_id == test_run_id, AuditLog.action == "execution_session",
    ).with_for_update().populate_existing().first()
    if session is None:
        raise HTTPException(status_code=409, detail="执行轮次不属于当前测试单")
    if session.actor_id != actor_id:
        raise HTTPException(status_code=403, detail="只能操作本人发起的执行轮次")
    return session


def _execution_session_read(session) -> TestRunExecutionSessionRead:
    return TestRunExecutionSessionRead(
        id=session.id, test_run_id=session.object_id,
        case_ids=session.after_data["case_ids"],
        result_summary=session.after_data["result_summary"], ended=session.after_data["ended"],
    )


def start_test_run_execution_session(db: Session, test_run_id: int, actor_id: int):
    test_run = _locked_mutable_test_run(db, test_run_id)
    case_ids = [row.id for row in db.query(TestRunCase).filter(
        TestRunCase.test_run_id == test_run.id,
    ).order_by(TestRunCase.id).with_for_update().all()]
    if not case_ids:
        raise HTTPException(status_code=409, detail="测试单尚未选择用例")
    session = AuditLog(actor_id=actor_id, action="execution_session", object_type="test_run",
                       object_id=test_run.id, after_data={
                           "case_ids": case_ids, "results": {}, "ended": False,
                           "result_summary": _execution_round_summary(case_ids, {}),
                       })
    db.add(session)
    db.commit()
    db.refresh(session)
    return _execution_session_read(session)


def finish_test_run_execution_session(db: Session, test_run_id: int, session_id: int, actor_id: int):
    # Finishing a round records a snapshot; it does not change the run's lifecycle.
    _lock_stable_test_run(db, test_run_id)
    session = _execution_session(db, test_run_id, session_id, actor_id)
    if not session.after_data["ended"]:
        db.add(AuditLog(actor_id=actor_id, action="execution", object_type="test_run",
                        object_id=test_run_id, after_data={"result_summary": session.after_data["result_summary"]}))
        session.after_data = {**session.after_data, "ended": True}
        db.commit()
        db.refresh(session)
    return _execution_session_read(session)


def list_test_run_cases(db: Session, actor, *, test_run_id: int | None = None) -> list[TestRunCase]:
    query = db.query(TestRunCase).join(TestRun, TestRun.id == TestRunCase.test_run_id).filter(TestRun.deleted == 0)
    if test_run_id is not None:
        test_run = _get_active_test_run(db, test_run_id)
        ensure_project_view_permission(db, test_run.project_id, actor)
        query = query.filter(TestRun.id == test_run_id)
    else:
        query = query.filter(TestRun.project_id.in_(visible_project_ids(db, actor)))
    return query.order_by(TestRunCase.id.desc()).all()


def _get_active_test_run(
    db: Session,
    test_run_id: int,
    *,
    for_update: bool = False,
    populate_existing: bool = False,
) -> TestRun:
    query = db.query(TestRun).filter(TestRun.id == test_run_id, TestRun.deleted == 0)
    if for_update:
        query = query.with_for_update()
    if populate_existing:
        query = query.populate_existing()
    test_run = query.first()
    if not test_run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run not found")
    return test_run


def _get_test_run_case(db: Session, run_case_id: int) -> TestRunCase:
    run_case = db.query(TestRunCase).filter(TestRunCase.id == run_case_id).first()
    if not run_case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run case not found")
    return run_case


def _locked_mutable_test_run(db: Session, test_run_id: int, *, allow_finished: bool = False) -> TestRun:
    test_run, locked_iterations = _lock_stable_test_run(db, test_run_id)
    _ensure_locked_test_run_iterations_mutable_and_in_scope(
        db,
        test_run,
        locked_iterations,
        target_iteration_id=test_run.iteration_id,
        target_project_id=test_run.project_id,
    )
    if not allow_finished:
        _ensure_run_open(test_run)
    return test_run


def _ensure_run_open(test_run: TestRun) -> None:
    if test_run.status == "finished":
        raise HTTPException(status_code=409, detail={
            "code": "TEST_RUN_FINISHED", "message": "测试单已完成，请先重新执行后再调整用例或保存执行结果",
        })


def _result_summary(rows) -> dict[str, int]:
    summary = {key: 0 for key in ("total", "not_run", "passed", "failed", "blocked", "ignored", "unavailable")}
    for record, case in rows:
        summary["total"] += 1
        summary[record.result if record.result in {"passed", "failed", "blocked", "ignored"} else "not_run"] += 1
        if case is None:
            summary["unavailable"] += 1
    return summary


def _record_lifecycle(db, test_run, action, target_status, actor_id, *, reason=None, summary=None):
    operation_time = datetime.now().replace(microsecond=0)
    db.add(AuditLog(
        actor_id=actor_id, action=action, object_type="test_run", object_id=test_run.id,
        create_time=operation_time,
        before_data={"status": test_run.status},
        after_data={"status": target_status, "reason": reason, "result_summary": summary},
    ))
    test_run.status = target_status
    test_run.updater_id = actor_id
    if action == "start" and test_run.actual_started_at is None:
        test_run.actual_started_at = operation_time
    elif action == "complete":
        test_run.actual_completed_at = operation_time
    elif action == "reopen":
        test_run.actual_completed_at = None


def complete_test_run(db: Session, test_run_id: int, payload: TestRunCompleteRequest, actor_id: int) -> TestRun:
    test_run = _locked_mutable_test_run(db, test_run_id)
    if test_run.status != "running":
        raise HTTPException(status_code=409, detail={"code": "TEST_RUN_NOT_RUNNING", "message": "测试单尚未开始执行，不能完成"})
    rows = db.query(TestRunCase, TestCase).outerjoin(TestCase, and_(
        TestCase.id == TestRunCase.test_case_id, TestCase.project_id == test_run.project_id, TestCase.deleted == 0,
    )).filter(TestRunCase.test_run_id == test_run.id).with_for_update().populate_existing().all()
    summary = _result_summary(rows)
    if not summary["total"]:
        raise HTTPException(status_code=409, detail={"code": "TEST_RUN_EMPTY", "message": "测试单尚未选择用例，不能完成"})
    reason = (payload.reason or "").strip() or None
    if (summary["not_run"] or summary["blocked"] or summary["unavailable"]) and not (payload.confirm_incomplete and reason):
        raise HTTPException(status_code=422, detail={
            "code": "TEST_RUN_INCOMPLETE", "message": "存在未执行、阻塞或不可用用例，请确认并填写完成原因", "result_summary": summary,
        })
    _record_lifecycle(db, test_run, "complete", "finished", actor_id, reason=reason, summary=summary)
    db.commit()
    db.refresh(test_run)
    return test_run


def reopen_test_run(db: Session, test_run_id: int, actor_id: int) -> TestRun:
    test_run = _locked_mutable_test_run(db, test_run_id, allow_finished=True)
    if test_run.status != "finished":
        raise HTTPException(status_code=409, detail={"code": "TEST_RUN_NOT_FINISHED", "message": "只有已完成的测试单才能重新执行"})
    _record_lifecycle(db, test_run, "reopen", "running", actor_id)
    db.commit()
    db.refresh(test_run)
    return test_run


def _lock_stable_test_run(
    db: Session,
    test_run_id: int,
    *,
    target_iteration_id: int | None = None,
) -> tuple[TestRun, dict[int, object]]:
    for _attempt in range(TEST_RUN_LOCK_RETRY_LIMIT):
        preview = _get_active_test_run(db, test_run_id)
        locked_iterations = lock_iterations_for_mutation(
            db,
            {iteration_id for iteration_id in (preview.iteration_id, target_iteration_id) if iteration_id is not None},
        )
        test_run = _get_active_test_run(db, test_run_id, for_update=True, populate_existing=True)
        if test_run.iteration_id is None or test_run.iteration_id in locked_iterations:
            return test_run, locked_iterations
        db.rollback()

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "ITERATION_STATE_CONFLICT",
            "message": "Test run iteration membership changed during mutation; refresh and retry",
        },
    )


def _ensure_locked_test_run_iterations_mutable_and_in_scope(
    db: Session,
    test_run: TestRun,
    locked_iterations: dict[int, object],
    *,
    target_iteration_id: int | None,
    target_project_id: int,
) -> None:
    iteration_project_ids = {
        test_run.iteration_id: test_run.project_id,
        target_iteration_id: target_project_id,
    }
    for iteration_id, iteration in locked_iterations.items():
        ensure_iteration_mutable(iteration)
        project_id = iteration_project_ids[iteration_id]
        if project_id not in iteration_scoped_project_ids(db, iteration_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Test run project is outside iteration scope",
            )


def _ensure_test_run_iteration_mutable_and_in_scope(
    db: Session,
    *,
    iteration_project_ids: dict[int | None, int],
) -> None:
    locked_iterations = lock_iterations_for_mutation(db, set(iteration_project_ids))
    for iteration in locked_iterations.values():
        ensure_iteration_mutable(iteration)
        project_id = iteration_project_ids[iteration.id]
        if project_id not in iteration_scoped_project_ids(db, iteration.id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Test run project is outside iteration scope",
            )
