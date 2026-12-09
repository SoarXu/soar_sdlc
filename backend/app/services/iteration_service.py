from datetime import date, datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.iteration import Iteration, IterationProject
from app.models.audit_log import AuditLog
from app.models.bug import Bug
from app.models.project import Project
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.test_case import TestCase
from app.models.test_run import TestRun
from app.models.user import User
from app.models.workflow_definition import WorkflowState, WorkflowTransition
from app.models.work_item_iteration_history import WorkItemIterationHistory
from app.services.lifecycle_service import project_lifecycle_phase
from app.services.status_operation_service import create_status_operation, list_status_operations
from app.services.iteration_completion_snapshot_service import get_completion_snapshot
from app.services.project_permission_service import is_system_admin, visible_project_ids
from app.services.iteration_assignment_service import (
    ELIGIBLE_ITERATION_CATEGORIES,
    fallback_iteration_for_project,
)
from app.services.workflow_state_query_service import is_terminal_state, non_terminal_state_clause
from app.services.workflow_state_service import initial_system_workflow_values
from app.services.work_item_iteration_history_service import (
    move_requirement_dependents_to_iteration,
    move_work_item_to_iteration,
)
from app.views.iteration_view import DeferIterationWorkItemsRequest, IterationCreate, IterationUpdate
from app.views.status_operation_view import StatusOperationCreate


def list_iterations(
    db: Session,
    project_id: int | None = None,
) -> list[dict]:
    query = db.query(Iteration).filter(Iteration.deleted == 0)
    if project_id:
        subquery = db.query(IterationProject.iteration_id).filter(IterationProject.project_id == project_id)
        query = query.filter(Iteration.id.in_(subquery))
    iterations = query.order_by(Iteration.id.desc()).all()

    result = []
    for it in iterations:
        ip_records = db.query(IterationProject).filter(IterationProject.iteration_id == it.id).all()
        project_ids = [ip.project_id for ip in ip_records]
        result.append(_iteration_to_dict(it, project_ids))
    return result


def create_iteration(db: Session, payload: IterationCreate) -> dict:
    data = payload.model_dump()
    project_id = data.pop("project_id", None)
    project_ids = data.pop("project_ids", [])
    if project_id and not project_ids:
        project_ids = [project_id]
    _validate_iteration_projects(db, project_ids)
    data["lifecycle_phase"] = project_lifecycle_phase(db, project_ids[0] if project_ids else None)
    data.update(initial_system_workflow_values(db, "iteration"))

    iteration = Iteration(**data)
    db.add(iteration)
    db.flush()

    for pid in project_ids:
        db.add(IterationProject(iteration_id=iteration.id, project_id=pid))
    db.commit()
    db.refresh(iteration)

    return _iteration_to_dict(iteration, project_ids)


def update_iteration(
    db: Session,
    iteration_id: int,
    payload: IterationUpdate,
    actor_id: int | None = None,
) -> dict:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    data = payload.model_dump(exclude_unset=True)
    ensure_iteration_mutable(iteration)
    project_id = data.pop("project_id", None)
    project_ids = data.pop("project_ids", None)
    if project_id and project_ids is None:
        project_ids = [project_id]

    if project_ids is not None:
        _validate_iteration_projects(db, project_ids)
        db.query(IterationProject).filter(IterationProject.iteration_id == iteration_id).delete()
        for pid in project_ids:
            db.add(IterationProject(iteration_id=iteration_id, project_id=pid))
        db.flush()
        _unlink_out_of_scope_iteration_items(db, iteration_id, actor_id=actor_id)

    for field, value in data.items():
        setattr(iteration, field, value)
    db.commit()
    db.refresh(iteration)

    ip_records = db.query(IterationProject).filter(IterationProject.iteration_id == iteration.id).all()
    result_project_ids = [ip.project_id for ip in ip_records]

    return _iteration_to_dict(iteration, result_project_ids)


def delete_iteration(db: Session, iteration_id: int) -> None:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    targets_by_project: dict[int, int] = {}
    for model in (Requirement, Task, Bug):
        items = (
            db.query(model)
            .filter(model.deleted == 0, model.iteration_id == iteration_id)
            .order_by(model.id.asc())
            .with_for_update()
            .all()
        )
        for item in items:
            target_id = targets_by_project.get(item.project_id)
            if target_id is None:
                target_id = fallback_iteration_for_project(
                    db,
                    item.project_id,
                    exclude_iteration_id=iteration_id,
                ).id
                targets_by_project[item.project_id] = target_id
            move_work_item_to_iteration(
                db,
                item,
                target_id,
                actor_id=None,
                reason="iteration_deleted",
            )
    iteration.deleted = 1
    iteration.delete_time = datetime.now()
    db.commit()


def defer_work_items(
    db: Session,
    iteration_id: int,
    payload: DeferIterationWorkItemsRequest,
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> dict:
    defer_reason = (payload.defer_reason or payload.remark or "").strip() or None
    locked_iterations = lock_iterations_for_mutation(db, {iteration_id, payload.target_iteration_id})
    source_iteration = locked_iterations[iteration_id]
    target_iteration = locked_iterations[payload.target_iteration_id]
    ensure_delivery_iteration(source_iteration)
    ensure_delivery_iteration(target_iteration)
    ensure_iteration_mutable(source_iteration)
    ensure_iteration_mutable(target_iteration)
    if source_iteration.id == target_iteration.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标迭代不能和当前迭代相同")

    target_project_ids = _iteration_scoped_project_ids(db, target_iteration.id)
    requirements = _unfinished_requirements_for_defer(db, source_iteration.id, payload.requirement_ids)
    direct_tasks = _unfinished_direct_tasks_for_defer(db, source_iteration.id, payload.task_ids)
    allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
    if allowed_project_ids is not None:
        if payload.requirement_ids is None:
            requirements = [item for item in requirements if item.project_id in allowed_project_ids]
        if payload.task_ids is None:
            direct_tasks = [item for item in direct_tasks if item.project_id in allowed_project_ids]
        _ensure_iteration_items_visible([*requirements, *direct_tasks], allowed_project_ids)

    if not requirements and not direct_tasks:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有可延期的未完成需求或任务")

    moved_requirement_ids = []
    moved_task_ids = []
    for requirement in requirements:
        if requirement.project_id not in target_project_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="存在需求不在目标迭代项目范围内")
        source_iteration_id = requirement.iteration_id
        move_work_item_to_iteration(
            db,
            requirement,
            target_iteration.id,
            actor_id=actor_id,
            reason="deferred",
            remark=defer_reason,
        )
        move_requirement_dependents_to_iteration(
            db,
            requirement.id,
            source_iteration_id,
            target_iteration.id,
            actor_id=actor_id,
            reason="deferred",
            remark=defer_reason,
            allowed_project_ids=allowed_project_ids,
        )
        moved_requirement_ids.append(requirement.id)

    for task in direct_tasks:
        if task.project_id not in target_project_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="存在任务不在目标迭代项目范围内")
        move_work_item_to_iteration(
            db,
            task,
            target_iteration.id,
            actor_id=actor_id,
            reason="deferred",
            remark=defer_reason,
        )
        moved_task_ids.append(task.id)

    db.commit()
    return {"moved_requirement_ids": moved_requirement_ids, "moved_task_ids": moved_task_ids}


def list_iteration_status_operations(db: Session, iteration_id: int) -> list[dict]:
    _get_active_iteration(db, iteration_id)
    return list_status_operations(db, "iteration", iteration_id)


def get_iteration_detail(db: Session, iteration_id: int, actor: User) -> dict:
    iteration = _get_active_iteration(db, iteration_id)
    ensure_delivery_iteration(iteration)
    project_ids = _iteration_project_ids(db, iteration_id)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id)
    allowed_project_ids = None if is_system_admin(db, actor.id) else visible_project_ids(db, actor)
    if allowed_project_ids is not None:
        scoped_project_ids &= allowed_project_ids
    requirements = _linked_requirements(db, iteration_id)
    if allowed_project_ids is not None:
        requirements = [item for item in requirements if item.project_id in allowed_project_ids]
    requirement_ids = [item.id for item in requirements]
    requirement_task_query = db.query(Task).filter(Task.deleted == 0, Task.requirement_id.in_(requirement_ids))
    direct_task_query = db.query(Task).filter(Task.deleted == 0, Task.iteration_id == iteration_id)
    tasks_by_id = {
        task.id: task for task in [*requirement_task_query.all(), *direct_task_query.all()]
        if allowed_project_ids is None or task.project_id in allowed_project_ids
    }
    test_cases = (
        db.query(TestCase)
        .filter(TestCase.deleted == 0, TestCase.requirement_id.in_(requirement_ids))
        .order_by(TestCase.id.desc())
        .all()
        if requirement_ids else []
    )
    bugs = (
        db.query(Bug)
        .filter(Bug.deleted == 0, Bug.iteration_id == iteration_id)
        .order_by(Bug.id.desc())
        .all()
    )
    historical_bugs = _historical_bugs(db, iteration_id, {bug.id for bug in bugs}, allowed_project_ids)
    completion_snapshot = get_completion_snapshot(db, iteration_id, allowed_project_ids)
    test_runs = db.query(TestRun).filter(TestRun.deleted == 0, TestRun.iteration_id == iteration_id).all()
    if allowed_project_ids is not None:
        test_cases = [item for item in test_cases if item.project_id in allowed_project_ids]
        bugs = [item for item in bugs if item.project_id in allowed_project_ids]
        test_runs = [item for item in test_runs if item.project_id in allowed_project_ids]
    covered_requirement_ids = {case.requirement_id for case in test_cases if case.requirement_id}
    snapshot_counts = (completion_snapshot or {}).get("counts", {})
    snapshot_terminal_counts = (completion_snapshot or {}).get("terminal_counts", {})
    requirement_total = int(snapshot_counts.get("requirement", len(requirements)))
    closed_requirement_total = int(snapshot_terminal_counts.get("requirement", len([item for item in requirements if is_terminal_state(item)])))
    task_total = int(snapshot_counts.get("task", len(tasks_by_id)))
    closed_task_total = int(snapshot_terminal_counts.get("task", len([item for item in tasks_by_id.values() if is_terminal_state(item)])))
    bug_total = int(snapshot_counts.get("bug", len(bugs)))
    closed_bug_total = int(snapshot_terminal_counts.get("bug", len([item for item in bugs if is_terminal_state(item)])))
    test_run_total = int(snapshot_counts.get("test_run", len(test_runs)))
    closed_test_run_total = int(snapshot_terminal_counts.get("test_run", len([item for item in test_runs if item.status in {"finished", "completed", "canceled", "closed"}])))
    detail_project_ids = _merge_detail_project_ids(project_ids, requirements, tasks_by_id.values(), test_cases, bugs)
    return {
        "iteration": _iteration_to_dict(iteration, project_ids),
        "projects": _projects_to_tree(db, detail_project_ids, allowed_project_ids),
        "requirements": [_model_to_dict(item) for item in requirements],
        "tasks": [_model_to_dict(item) for item in sorted(tasks_by_id.values(), key=lambda item: item.id, reverse=True)],
        "test_cases": [_model_to_dict(item) for item in test_cases],
        "bugs": [_model_to_dict(item) for item in bugs],
        "historical_bugs": historical_bugs,
        "completion_snapshot": completion_snapshot,
        "metrics": {
            "requirement_total": requirement_total,
            "closed_requirement_total": closed_requirement_total,
            "task_total": task_total,
            "closed_task_total": closed_task_total,
            "bug_total": bug_total,
            "closed_bug_total": closed_bug_total,
            "test_run_total": test_run_total,
            "closed_test_run_total": closed_test_run_total,
            "progress_rate": _rate(closed_requirement_total, requirement_total),
            "covered_requirement_total": len(covered_requirement_ids),
            "test_coverage_rate": _rate(len(covered_requirement_ids), requirement_total),
        },
        "scoped_project_ids": sorted(scoped_project_ids),
    }


def available_requirements(db: Session, iteration_id: int, actor: User) -> list[Requirement]:
    target = _get_active_iteration(db, iteration_id)
    ensure_delivery_iteration(target)
    ensure_iteration_mutable(target)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id) & visible_project_ids(db, actor)
    source_iteration_ids = _eligible_source_iteration_ids(db, iteration_id)
    if not source_iteration_ids:
        return []
    return (
        db.query(Requirement)
        .filter(
            Requirement.deleted == 0,
            Requirement.project_id.in_(scoped_project_ids),
            Requirement.iteration_id.in_(source_iteration_ids),
        )
        .order_by(Requirement.id.desc())
        .all()
    )


def link_requirements(
    db: Session,
    iteration_id: int,
    requirement_ids: list[int],
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> list[Requirement]:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id)
    requirements = (
        db.query(Requirement)
        .filter(Requirement.deleted == 0, Requirement.id.in_(requirement_ids))
        .order_by(Requirement.id.asc())
        .with_for_update()
        .all()
    )
    if len(requirements) != len(set(requirement_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需求不存在")
    allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
    _ensure_iteration_items_visible(requirements, allowed_project_ids)
    for requirement in requirements:
        if requirement.project_id not in scoped_project_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需求不在迭代项目范围内")
        source_iteration_id = requirement.iteration_id
        _ensure_eligible_source_iteration(db, source_iteration_id, iteration_id)
        move_work_item_to_iteration(db, requirement, iteration_id, actor_id=actor_id, reason="linked")
        move_requirement_dependents_to_iteration(
            db,
            requirement.id,
            source_iteration_id,
            iteration_id,
            actor_id=actor_id,
            reason="linked",
            allowed_project_ids=allowed_project_ids,
        )
    db.commit()
    return _visible_iteration_items(_linked_requirements(db, iteration_id), allowed_project_ids)


def unlink_requirement(
    db: Session,
    iteration_id: int,
    requirement_id: int,
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> None:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    requirement = (
        db.query(Requirement)
        .filter(Requirement.id == requirement_id, Requirement.deleted == 0)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if requirement and requirement.iteration_id == iteration_id:
        allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
        _ensure_iteration_items_visible([requirement], allowed_project_ids)
        target = fallback_iteration_for_project(
            db, requirement.project_id, exclude_iteration_id=iteration_id
        )
        source_iteration_id = requirement.iteration_id
        move_work_item_to_iteration(db, requirement, target.id, actor_id=actor_id, reason="unlinked")
        move_requirement_dependents_to_iteration(
            db,
            requirement.id,
            source_iteration_id,
            target.id,
            actor_id=actor_id,
            reason="unlinked",
            allowed_project_ids=allowed_project_ids,
        )
        db.commit()


def available_tasks(db: Session, iteration_id: int, actor: User) -> list[Task]:
    target = _get_active_iteration(db, iteration_id)
    ensure_delivery_iteration(target)
    ensure_iteration_mutable(target)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id) & visible_project_ids(db, actor)
    source_iteration_ids = _eligible_source_iteration_ids(db, iteration_id)
    if not source_iteration_ids:
        return []
    return (
        db.query(Task)
        .filter(
            Task.deleted == 0,
            Task.parent_task_id.is_(None),
            Task.project_id.in_(scoped_project_ids),
            Task.iteration_id.in_(source_iteration_ids),
            Task.requirement_id.is_(None),
        )
        .order_by(Task.id.desc())
        .all()
    )


def link_tasks(
    db: Session,
    iteration_id: int,
    task_ids: list[int],
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> list[Task]:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id)
    tasks = (
        db.query(Task).filter(Task.deleted == 0, Task.id.in_(task_ids))
        .order_by(Task.id.asc()).with_for_update().all()
    )
    if len(tasks) != len(set(task_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="任务不存在")
    allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
    _ensure_iteration_items_visible(tasks, allowed_project_ids)
    for task in tasks:
        if task.parent_task_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "CHILD_TASK_SCOPE_IMMUTABLE",
                    "message": "子任务的项目、需求和迭代由父任务统一管理。",
                },
            )
        if task.project_id not in scoped_project_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="任务不在迭代项目范围内")
        if task.requirement_id is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="关联需求的任务必须随需求移动")
        _ensure_eligible_source_iteration(db, task.iteration_id, iteration_id)
        move_work_item_to_iteration(db, task, iteration_id, actor_id=actor_id, reason="linked")
    db.commit()
    linked_tasks = db.query(Task).filter(Task.deleted == 0, Task.iteration_id == iteration_id).order_by(Task.id.desc()).all()
    return _visible_iteration_items(linked_tasks, allowed_project_ids)


def unlink_task(
    db: Session,
    iteration_id: int,
    task_id: int,
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> None:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    task = db.query(Task).filter(Task.id == task_id, Task.deleted == 0).with_for_update().first()
    if task and task.iteration_id == iteration_id:
        allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
        _ensure_iteration_items_visible([task], allowed_project_ids)
        if task.parent_task_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "CHILD_TASK_SCOPE_IMMUTABLE",
                    "message": "子任务的项目、需求和迭代由父任务统一管理。",
                },
            )
        target = fallback_iteration_for_project(db, task.project_id, exclude_iteration_id=iteration_id)
        move_work_item_to_iteration(db, task, target.id, actor_id=actor_id, reason="unlinked")
        db.commit()


def link_bugs(
    db: Session,
    iteration_id: int,
    bug_ids: list[int],
    actor_id: int | None = None,
    *,
    actor: User | None = None,
) -> list[Bug]:
    iteration = _get_active_iteration(db, iteration_id, for_update=True)
    ensure_delivery_iteration(iteration)
    ensure_iteration_mutable(iteration)
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id)
    bugs = (
        db.query(Bug)
        .filter(Bug.deleted == 0, Bug.id.in_(bug_ids))
        .order_by(Bug.id.asc())
        .with_for_update()
        .all()
    )
    if len(bugs) != len(set(bug_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Bug 不存在")
    allowed_project_ids = visible_project_ids(db, actor) if actor is not None else None
    _ensure_iteration_items_visible(bugs, allowed_project_ids)
    for bug in bugs:
        if bug.project_id not in scoped_project_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Bug 不在迭代项目范围内")
        _ensure_eligible_source_iteration(db, bug.iteration_id, iteration_id)
        move_work_item_to_iteration(db, bug, iteration_id, actor_id=actor_id, reason="linked")
    db.commit()
    linked_bugs = (
        db.query(Bug)
        .filter(Bug.deleted == 0, Bug.iteration_id == iteration_id)
        .order_by(Bug.id.desc())
        .all()
    )
    return _visible_iteration_items(linked_bugs, allowed_project_ids)


def _visible_iteration_items(items: list, allowed_project_ids: set[int] | None) -> list:
    if allowed_project_ids is None:
        return items
    return [item for item in items if item.project_id in allowed_project_ids]


def _ensure_iteration_items_visible(items: list, allowed_project_ids: set[int] | None) -> None:
    if allowed_project_ids is not None and any(item.project_id not in allowed_project_ids for item in items):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问工作项所属项目")


def _unlink_out_of_scope_iteration_items(
    db: Session,
    iteration_id: int,
    actor_id: int | None = None,
) -> None:
    scoped_project_ids = _iteration_scoped_project_ids(db, iteration_id)
    _unlink_out_of_scope_model_items(db, Requirement, iteration_id, scoped_project_ids, actor_id)
    _unlink_out_of_scope_model_items(db, Task, iteration_id, scoped_project_ids, actor_id)
    _unlink_out_of_scope_model_items(db, TestCase, iteration_id, scoped_project_ids, actor_id)
    _unlink_out_of_scope_model_items(db, Bug, iteration_id, scoped_project_ids, actor_id)


def _unlink_out_of_scope_model_items(
    db: Session,
    model,
    iteration_id: int,
    scoped_project_ids: set[int],
    actor_id: int | None,
) -> None:
    items = db.query(model).filter(model.deleted == 0, model.iteration_id == iteration_id).all()
    for item in items:
        if item.project_id not in scoped_project_ids:
            if model is TestCase:
                item.iteration_id = None
            elif model in {Requirement, Task, Bug}:
                target = fallback_iteration_for_project(
                    db, item.project_id, exclude_iteration_id=iteration_id
                )
                move_work_item_to_iteration(
                    db,
                    item,
                    target.id,
                    actor_id=actor_id,
                    reason="iteration_project_scope_removed",
                )


def _get_active_iteration(db: Session, iteration_id: int, *, for_update: bool = False) -> Iteration:
    query = db.query(Iteration).filter(Iteration.id == iteration_id, Iteration.deleted == 0)
    if for_update:
        query = query.with_for_update()
    iteration = query.first()
    if not iteration:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Iteration not found")
    return iteration


def ensure_iteration_mutable(iteration: Iteration) -> None:
    if is_terminal_state(iteration):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ITERATION_NOT_MUTABLE",
                "message": "已结束迭代不允许修改工作项范围",
                "iteration_id": iteration.id,
            },
        )


def ensure_delivery_iteration(iteration: Iteration) -> None:
    return None


def ensure_iteration_assignment_mutable(
    db: Session,
    current_iteration_id: int | None,
    target_iteration_id: int | None,
) -> None:
    for iteration in lock_iterations_for_mutation(db, {current_iteration_id, target_iteration_id}).values():
        ensure_iteration_mutable(iteration)


def lock_iterations_for_mutation(
    db: Session,
    iteration_ids: set[int | None],
) -> dict[int, Iteration]:
    ids = sorted(int(iteration_id) for iteration_id in iteration_ids if iteration_id is not None)
    return {
        iteration_id: _get_active_iteration(db, iteration_id, for_update=True)
        for iteration_id in ids
    }


def is_iteration_active(db: Session, iteration: Iteration) -> bool:
    return bool(
        db.query(WorkflowTransition.id)
        .filter(
            WorkflowTransition.definition_id == iteration.workflow_definition_id,
            WorkflowTransition.from_state_id == iteration.current_state_id,
            WorkflowTransition.action_key.in_(("complete", "cancel")),
            WorkflowTransition.enabled.is_(True),
        )
        .first()
    )


def iteration_scoped_project_ids(db: Session, iteration_id: int) -> set[int]:
    return _iteration_scoped_project_ids(db, iteration_id)


def _iteration_to_dict(iteration: Iteration, project_ids: list[int]) -> dict:
    return {
        "id": iteration.id,
        "workflow_definition_id": iteration.workflow_definition_id,
        "current_state_id": iteration.current_state_id,
        "status_name": iteration.status_name,
        "state_category": iteration.state_category,
        "project_id": project_ids[0] if project_ids else None,
        "project_ids": project_ids,
        "name": iteration.name,
        "owner_id": iteration.owner_id,
        "start_date": iteration.start_date,
        "end_date": iteration.end_date,
        "actual_start_date": iteration.actual_start_date,
        "actual_end_date": iteration.actual_end_date,
        "lifecycle_phase": iteration.lifecycle_phase,
        "goal": iteration.goal,
        "creator_id": iteration.creator_id,
        "updater_id": iteration.updater_id,
        "create_time": iteration.create_time,
        "update_time": iteration.update_time,
        "delete_time": iteration.delete_time,
    }


def _iteration_project_ids(db: Session, iteration_id: int) -> list[int]:
    return [
        item.project_id
        for item in db.query(IterationProject).filter(IterationProject.iteration_id == iteration_id).all()
    ]


def auto_start_due_iterations(db: Session, iteration_id: int | None = None) -> int:
    today = date.today()
    query = db.query(Iteration).filter(
        Iteration.deleted == 0,
        Iteration.current_state_id == WorkflowState.id,
        WorkflowState.definition_id == Iteration.workflow_definition_id,
        WorkflowState.category == "start",
        Iteration.start_date.isnot(None),
        Iteration.start_date <= today,
    )
    if iteration_id:
        query = query.filter(Iteration.id == iteration_id)
    iterations = query.all()
    started_count = 0
    for iteration in iterations:
        if _has_terminal_linked_project(db, iteration.id):
            continue
        _start_iteration_record(
            db,
            iteration,
            effective_date=iteration.start_date,
            remark="到达计划开始日期自动开始",
            actor_id=None,
        )
        started_count += 1
    if started_count:
        db.commit()
    return started_count


def _iteration_scoped_project_ids(db: Session, iteration_id: int) -> set[int]:
    _get_active_iteration(db, iteration_id)
    result: set[int] = set()
    for project_id in _iteration_project_ids(db, iteration_id):
        result.add(project_id)
        result.update(_collect_descendant_project_ids(db, project_id))
    return result


def _collect_descendant_project_ids(db: Session, project_id: int) -> set[int]:
    children = db.query(Project).filter(Project.parent_id == project_id, Project.deleted == 0).all()
    result = {child.id for child in children}
    for child in children:
        result.update(_collect_descendant_project_ids(db, child.id))
    return result


def _linked_requirements(db: Session, iteration_id: int) -> list[Requirement]:
    return (
        db.query(Requirement)
        .filter(Requirement.deleted == 0, Requirement.iteration_id == iteration_id)
        .order_by(Requirement.project_id.asc(), Requirement.id.desc())
        .all()
    )


def _historical_bugs(
    db: Session,
    iteration_id: int,
    current_bug_ids: set[int],
    allowed_project_ids: set[int] | None,
) -> list[dict]:
    rows = (
        db.query(WorkItemIterationHistory)
        .filter(
            WorkItemIterationHistory.object_type == "bug",
            WorkItemIterationHistory.iteration_id == iteration_id,
            WorkItemIterationHistory.left_at.isnot(None),
        )
        .order_by(WorkItemIterationHistory.left_at.desc(), WorkItemIterationHistory.id.desc())
        .all()
    )
    bug_ids = {row.object_id for row in rows if row.object_id not in current_bug_ids}
    bug_query = db.query(Bug).filter(Bug.id.in_(bug_ids))
    if allowed_project_ids is not None:
        bug_query = bug_query.filter(Bug.project_id.in_(allowed_project_ids))
    visible_bugs = {bug.id: bug for bug in bug_query.all()} if bug_ids else {}
    current_iterations = {
        bug.id: bug.iteration_id
        for bug in visible_bugs.values() if not bug.deleted
    }
    return [
        {
            "id": row.object_id,
            "title": row.title_snapshot,
            "status_name_at_leave": row.status_name_snapshot,
            "state_id_at_leave": row.state_id_snapshot,
            "owner_id_at_leave": row.owner_id_snapshot,
            "left_at": row.left_at,
            "leave_reason": row.leave_reason,
            "current_iteration_id": current_iterations.get(row.object_id),
        }
        for row in rows
        if row.object_id in bug_ids and (allowed_project_ids is None or row.object_id in visible_bugs)
    ]


def _linked_tasks(db: Session, iteration_id: int, requirement_ids: list[int]) -> list[Task]:
    tasks_by_id = {}
    if requirement_ids:
        for task in db.query(Task).filter(Task.deleted == 0, Task.requirement_id.in_(requirement_ids)).all():
            tasks_by_id[task.id] = task
    for task in db.query(Task).filter(Task.deleted == 0, Task.iteration_id == iteration_id).all():
        tasks_by_id[task.id] = task
    return list(tasks_by_id.values())


def _eligible_source_iteration_ids(db: Session, target_iteration_id: int) -> list[int]:
    return [
        row.id
        for row in (
            db.query(Iteration.id)
            .join(WorkflowState, WorkflowState.id == Iteration.current_state_id)
            .filter(
                Iteration.deleted == 0,
                Iteration.id != target_iteration_id,
                WorkflowState.category.in_(ELIGIBLE_ITERATION_CATEGORIES),
            )
            .all()
        )
    ]


def _ensure_eligible_source_iteration(
    db: Session, source_iteration_id: int | None, target_iteration_id: int
) -> None:
    if source_iteration_id == target_iteration_id:
        return
    if source_iteration_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="工作项未关联来源迭代")
    source = _get_active_iteration(db, source_iteration_id, for_update=True)
    ensure_iteration_mutable(source)
    if source.state_category not in ELIGIBLE_ITERATION_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ITERATION_NOT_MUTABLE",
                "message": "来源迭代不允许移动工作项",
                "iteration_id": source.id,
            },
        )


def _unfinished_requirements_for_defer(
    db: Session,
    iteration_id: int,
    requirement_ids: list[int] | None = None,
) -> list[Requirement]:
    query = db.query(Requirement).filter(
        Requirement.deleted == 0,
        Requirement.iteration_id == iteration_id,
        non_terminal_state_clause(Requirement),
    )
    if requirement_ids is not None:
        if not requirement_ids:
            return []
        query = query.filter(Requirement.id.in_(requirement_ids))
    requirements = query.order_by(Requirement.id.desc()).all()
    if requirement_ids is not None and len(requirements) != len(set(requirement_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="存在需求不属于当前迭代或已完成")
    return requirements


def _unfinished_direct_tasks_for_defer(
    db: Session,
    iteration_id: int,
    task_ids: list[int] | None = None,
) -> list[Task]:
    query = db.query(Task).filter(
        Task.deleted == 0,
        Task.iteration_id == iteration_id,
        non_terminal_state_clause(Task),
    )
    if task_ids is not None:
        if not task_ids:
            return []
        query = query.filter(Task.id.in_(task_ids))
    tasks = query.order_by(Task.id.desc()).all()
    if task_ids is not None and len(tasks) != len(set(task_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="存在任务不属于当前迭代或已完成")
    return tasks


def _start_iteration_record(
    db: Session,
    iteration: Iteration,
    effective_date: date,
    remark: str | None = None,
    actor_id: int | None = None,
) -> None:
    transition = (
        db.query(WorkflowTransition)
        .filter(
            WorkflowTransition.definition_id == iteration.workflow_definition_id,
            WorkflowTransition.from_state_id == iteration.current_state_id,
            WorkflowTransition.action_key == "start",
            WorkflowTransition.enabled.is_(True),
        )
        .one_or_none()
    )
    if not transition:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Iteration start transition is not available")
    from_state = db.query(WorkflowState).filter(WorkflowState.id == iteration.current_state_id).one()
    to_state = db.query(WorkflowState).filter(
        WorkflowState.id == transition.to_state_id,
        WorkflowState.definition_id == iteration.workflow_definition_id,
    ).one()
    iteration.current_state_id = to_state.id
    iteration.actual_start_date = effective_date
    payload = StatusOperationCreate(effective_time=datetime.combine(effective_date, datetime.min.time()), remark=remark)
    create_status_operation(
        db,
        object_type="iteration",
        object_id=iteration.id,
        action="start",
        from_status=from_state.status_name,
        to_status=to_state.status_name,
        workflow_definition_id=iteration.workflow_definition_id,
        from_state_id=from_state.id,
        to_state_id=to_state.id,
        from_state_name=from_state.status_name,
        to_state_name=to_state.status_name,
        payload=payload,
        actor_id=actor_id,
    )
def _projects_to_tree(
    db: Session, project_ids: list[int], allowed_project_ids: set[int] | None
) -> list[dict]:
    root_project_ids = _top_level_project_ids(db, project_ids, allowed_project_ids)
    roots = db.query(Project).filter(Project.deleted == 0, Project.id.in_(root_project_ids)).order_by(Project.id.asc()).all()
    return [_project_node(db, project, allowed_project_ids) for project in roots]


def _merge_detail_project_ids(project_ids: list[int], *item_groups) -> list[int]:
    result = set(project_ids)
    for items in item_groups:
        for item in items:
            if item.project_id:
                result.add(item.project_id)
    return sorted(result)


def _top_level_project_ids(
    db: Session, project_ids: list[int], allowed_project_ids: set[int] | None
) -> list[int]:
    project_id_set = set(project_ids)
    result = []
    for project_id in project_ids:
        project = db.query(Project).filter(Project.deleted == 0, Project.id == project_id).first()
        parent_id = project.parent_id if project else None
        covered_by_ancestor = False
        visited = set()
        while parent_id and (allowed_project_ids is None or parent_id in allowed_project_ids):
            if parent_id in project_id_set:
                covered_by_ancestor = True
                break
            if parent_id in visited:
                break
            visited.add(parent_id)
            parent = db.query(Project).filter(Project.deleted == 0, Project.id == parent_id).first()
            parent_id = parent.parent_id if parent else None
        if not covered_by_ancestor:
            result.append(project_id)
    return result


def _project_node(db: Session, project: Project, allowed_project_ids: set[int] | None) -> dict:
    query = db.query(Project).filter(Project.deleted == 0, Project.parent_id == project.id)
    if allowed_project_ids is not None:
        query = query.filter(Project.id.in_(allowed_project_ids))
    children = query.order_by(Project.id.asc()).all()
    parent_id = project.parent_id
    if allowed_project_ids is not None and parent_id not in allowed_project_ids:
        parent_id = None
    return {
        "id": project.id,
        "name": project.name,
        "parent_id": parent_id,
        "owner_id": project.owner_id,
        "children": [_project_node(db, child, allowed_project_ids) for child in children],
    }


def _model_to_dict(model) -> dict:
    data = {column.name: getattr(model, column.name) for column in model.__table__.columns}
    if isinstance(model, (Requirement, Task, Bug)):
        data["status_name"] = model.status_name
        data["state_category"] = model.state_category
    return data


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0


def _validate_iteration_projects(db: Session, project_ids: list[int]) -> None:
    if not project_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="至少需要绑定一个项目")
    for pid in project_ids:
        project = db.query(Project).filter(Project.id == pid, Project.deleted == 0).first()
        if not project:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"项目 {pid} 不存在")
        if is_terminal_state(project):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"项目 {pid} 已关闭，不能关联迭代")


def _has_terminal_linked_project(db: Session, iteration_id: int) -> bool:
    projects = (
        db.query(Project)
        .join(IterationProject, IterationProject.project_id == Project.id)
        .filter(
            IterationProject.iteration_id == iteration_id,
            Project.deleted == 0,
        )
        .with_for_update()
        .all()
    )
    return any(is_terminal_state(project) for project in projects)
