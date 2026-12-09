from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.bug import Bug
from app.models.requirement import Requirement
from app.models.test_case import TestCase
from app.models.user import User
from app.services.project_permission_service import ensure_project_view_permission, visible_project_ids
from app.services.workflow_state_query_service import non_terminal_state_clause


PASSING_RESULTS = {"passed", "ignored"}
FAILING_RESULTS = {"failed", "blocked"}


def requirement_validation_cases(db: Session, requirement_id: int, actor: User) -> dict:
    requirement = db.query(Requirement).filter(Requirement.id == requirement_id, Requirement.deleted == 0).first()
    if not requirement:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Requirement not found")
    ensure_project_view_permission(db, requirement.project_id, actor)
    return _validation_cases_for_requirement(db, requirement.id, visible_project_ids(db, actor))


def _validation_cases_for_requirement(db: Session, requirement_id: int, allowed_project_ids: set[int]) -> dict:
    cases = (
        db.query(TestCase)
        .filter(
            TestCase.requirement_id == requirement_id,
            TestCase.deleted == 0,
            TestCase.project_id.in_(allowed_project_ids),
        )
        .order_by(TestCase.id.asc())
        .all()
    )
    items = [_case_item(db, case, allowed_project_ids) for case in cases]
    return {"summary": _summary(items), "items": items}


def bug_validation_context(db: Session, bug_id: int, actor: User) -> dict:
    bug = db.query(Bug).filter(Bug.id == bug_id, Bug.deleted == 0).first()
    if not bug:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Bug not found")
    ensure_project_view_permission(db, bug.project_id, actor)
    allowed_project_ids = visible_project_ids(db, actor)
    requirement = (
        db.query(Requirement).filter(Requirement.id == bug.requirement_id, Requirement.deleted == 0).first()
        if bug.requirement_id else None
    )
    requirement_id = requirement.id if requirement and requirement.project_id in allowed_project_ids else None
    if bug.test_case_id:
        test_case = (
            db.query(TestCase)
            .filter(
                TestCase.id == bug.test_case_id,
                TestCase.deleted == 0,
                TestCase.project_id.in_(allowed_project_ids),
            )
            .first()
        )
        if test_case:
            items = [_case_item(db, test_case, allowed_project_ids)]
            return {
                "source": "test_case",
                "requirement_id": requirement_id,
                "test_case_id": test_case.id,
                "summary": _summary(items),
                "items": items,
            }
    if requirement_id:
        data = _validation_cases_for_requirement(db, requirement_id, allowed_project_ids)
        return {
            "source": "requirement",
            "requirement_id": requirement_id,
            "test_case_id": None,
            "summary": data["summary"],
            "items": data["items"],
        }
    return {"source": "none", "requirement_id": None, "test_case_id": None, "summary": _summary([]), "items": []}


def _case_item(db: Session, test_case: TestCase, allowed_project_ids: set[int]) -> dict:
    return {
        "id": test_case.id,
        "project_id": test_case.project_id,
        "requirement_id": test_case.requirement_id,
        "iteration_id": test_case.iteration_id,
        "title": test_case.title,
        "case_type": test_case.case_type,
        "test_scope": test_case.test_scope,
        "test_scopes": test_case.test_scopes or ([test_case.test_scope] if test_case.test_scope else []),
        "default_tester_id": test_case.default_tester_id,
        "latest_execute_time": test_case.last_execute_time,
        "latest_result": test_case.last_execute_result,
        "open_bug_count": _open_bug_count(db, test_case.id, allowed_project_ids),
    }


def _open_bug_count(db: Session, test_case_id: int, allowed_project_ids: set[int]) -> int:
    return (
        db.query(Bug)
        .filter(
            Bug.test_case_id == test_case_id,
            Bug.deleted == 0,
            Bug.project_id.in_(allowed_project_ids),
            non_terminal_state_clause(Bug),
        )
        .count()
    )


def _summary(items: list[dict]) -> dict:
    summary = {"total": len(items), "passed": 0, "failed": 0, "blocked": 0, "ignored": 0, "pending": 0}
    for item in items:
        result = item.get("latest_result")
        if result in PASSING_RESULTS or result in FAILING_RESULTS:
            summary[result] += 1
        else:
            summary["pending"] += 1
    return summary
