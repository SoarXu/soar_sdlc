from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.bug import Bug
from app.models.iteration import Iteration
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.status_operation import StatusOperationLog
from app.models.work_item_iteration_history import WorkItemIterationHistory
from app.services.workflow_state_query_service import current_state_name, is_terminal_state


OBJECT_TYPE_BY_MODEL = {
    Requirement: "requirement",
    Task: "task",
    Bug: "bug",
}


def move_work_item_to_iteration(
    db: Session,
    item,
    target_iteration_id: int | None,
    *,
    actor_id: int | None = None,
    reason: str,
    remark: str | None = None,
    operation_log_id: int | None = None,
    record_same_iteration_transition: bool = False,
) -> None:
    object_type = OBJECT_TYPE_BY_MODEL[type(item)]
    db.refresh(item, with_for_update=True)
    current_iteration_id = getattr(item, "iteration_id", None)
    if current_iteration_id != target_iteration_id:
        # Keep every membership entry point subject to the state-matrix direction rule.
        from app.services.workflow_runtime_service import validate_work_item_iteration_move

        validate_work_item_iteration_move(db, item, target_iteration_id)
    open_rows = (
        db.query(WorkItemIterationHistory)
        .filter(
            WorkItemIterationHistory.object_type == object_type,
            WorkItemIterationHistory.object_id == item.id,
            WorkItemIterationHistory.left_at.is_(None),
        )
        .with_for_update()
        .all()
    )
    if current_iteration_id == target_iteration_id:
        if target_iteration_id and not any(row.iteration_id == target_iteration_id for row in open_rows):
            operation_log_id = operation_log_id or _create_membership_operation(
                db, item, object_type, current_iteration_id, target_iteration_id, actor_id, reason, remark
            )
            _open_history(db, object_type, item.id, target_iteration_id, actor_id, reason, operation_log_id)
            return
        if not target_iteration_id or not record_same_iteration_transition:
            return

    operation_log_id = operation_log_id or (
        None if reason == "reactivated" else _create_membership_operation(
            db, item, object_type, current_iteration_id, target_iteration_id, actor_id, reason, remark
        )
    )
    now = datetime.now()
    for row in open_rows:
        row.left_at = now
        row.left_by = actor_id
        row.leave_reason = reason
        row.title_snapshot = getattr(item, "title", None)
        row.state_id_snapshot = getattr(item, "current_state_id", None)
        row.status_name_snapshot = getattr(item, "status_name", None)
        row.owner_id_snapshot = getattr(item, "owner_id", None)
        row.operation_log_id = operation_log_id or row.operation_log_id

    item.iteration_id = target_iteration_id
    if target_iteration_id:
        _open_history(db, object_type, item.id, target_iteration_id, actor_id, reason, operation_log_id)
    if current_iteration_id != target_iteration_id:
        from app.services.workflow_runtime_service import activate_waiting_work_item_after_iteration_move

        activate_waiting_work_item_after_iteration_move(db, item, actor_id, reason)


def move_requirement_dependents_to_iteration(
    db: Session,
    requirement_id: int,
    source_iteration_id: int | None,
    target_iteration_id: int,
    *,
    actor_id: int | None,
    reason: str,
    remark: str | None = None,
    target_project_id: int | None = None,
    allowed_project_ids: set[int] | None = None,
) -> None:
    tasks = (
        db.query(Task)
        .filter(Task.deleted == 0, Task.requirement_id == requirement_id)
        .with_for_update()
        .all()
    )
    following_bugs = (
        db.query(Bug)
        .filter(
            Bug.deleted == 0,
            Bug.requirement_id == requirement_id,
            Bug.iteration_id == source_iteration_id,
        )
        .with_for_update()
        .all()
    )
    if allowed_project_ids is not None and any(
        item.project_id not in allowed_project_ids for item in [*tasks, *following_bugs]
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问关联工作项所属项目")
    _ensure_dependency_sources_mutable(db, [*tasks, *following_bugs], target_iteration_id)
    root_tasks = [task for task in tasks if task.parent_task_id is None]
    if root_tasks:
        from app.services.task_hierarchy_service import synchronize_task_tree_scope

        for root in root_tasks:
            synchronize_task_tree_scope(
                db,
                root,
                project_id=target_project_id if target_project_id is not None else root.project_id,
                requirement_id=requirement_id,
                iteration_id=target_iteration_id,
                actor_id=actor_id,
                reason=reason,
            )
    else:
        for task in tasks:
            move_work_item_to_iteration(
                db, task, target_iteration_id, actor_id=actor_id, reason=reason, remark=remark
            )
            if target_project_id is not None:
                task.project_id = target_project_id
    for bug in following_bugs:
        move_work_item_to_iteration(
            db, bug, target_iteration_id, actor_id=actor_id, reason=reason, remark=remark
        )


def _ensure_dependency_sources_mutable(db: Session, items: list, target_iteration_id: int) -> None:
    source_ids = {
        item.iteration_id
        for item in items
        if item.iteration_id is not None and item.iteration_id != target_iteration_id
    }
    if not source_ids:
        return
    sources = (
        db.query(Iteration)
        .filter(Iteration.id.in_(source_ids), Iteration.deleted == 0)
        .with_for_update()
        .all()
    )
    sources_by_id = {source.id: source for source in sources}
    for source_id in sorted(source_ids):
        source = sources_by_id.get(source_id)
        if source is None or is_terminal_state(source):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "ITERATION_NOT_MUTABLE",
                    "message": "依赖工作项所在迭代不允许移动工作项",
                    "iteration_id": source_id,
                },
            )


def list_iteration_history(db: Session, object_type: str, object_id: int) -> list[dict]:
    rows = (
        db.query(WorkItemIterationHistory)
        .filter(
            WorkItemIterationHistory.object_type == object_type,
            WorkItemIterationHistory.object_id == object_id,
        )
        .order_by(WorkItemIterationHistory.entered_at.asc(), WorkItemIterationHistory.id.asc())
        .all()
    )
    iteration_ids = {row.iteration_id for row in rows}
    names = {
        iteration.id: iteration.name
        for iteration in db.query(Iteration).filter(Iteration.id.in_(iteration_ids)).all()
    } if iteration_ids else {}
    return [
        {
            "iteration_id": row.iteration_id,
            "iteration_name": names.get(row.iteration_id),
            "entered_at": row.entered_at,
            "enter_reason": row.enter_reason,
            "left_at": row.left_at,
            "leave_reason": row.leave_reason,
            "status_name_at_leave": row.status_name_snapshot,
            "owner_id_at_leave": row.owner_id_snapshot,
        }
        for row in rows
    ]


def _open_history(
    db: Session,
    object_type: str,
    object_id: int,
    iteration_id: int,
    actor_id: int | None,
    reason: str,
    operation_log_id: int | None,
) -> None:
    db.add(
        WorkItemIterationHistory(
            object_type=object_type,
            object_id=object_id,
            iteration_id=iteration_id,
            entered_at=datetime.now(),
            entered_by=actor_id,
            enter_reason=reason,
            operation_log_id=operation_log_id,
        )
    )


def _create_membership_operation(
    db: Session,
    item,
    object_type: str,
    source_iteration_id: int | None,
    target_iteration_id: int | None,
    actor_id: int | None,
    reason: str,
    remark: str | None,
) -> int:
    action_by_reason = {
        "linked": "iteration_link",
        "created": "iteration_link",
        "linked_task_created": "iteration_link",
        "unlinked": "iteration_unlink",
        "deferred": "iteration_defer",
    }
    action = action_by_reason.get(reason, "iteration_move")
    state_name = current_state_name(item) or "iteration_membership"
    operation = StatusOperationLog(
        object_type=object_type,
        object_id=item.id,
        action=action,
        operation_kind="membership",
        workflow_definition_id=getattr(item, "workflow_definition_id", None),
        from_state_id=getattr(item, "current_state_id", None),
        to_state_id=getattr(item, "current_state_id", None),
        from_state_name=state_name,
        to_state_name=state_name,
        from_status=state_name,
        to_status=state_name,
        reason=reason,
        remark=remark,
        effective_time=datetime.now(),
        actor_id=actor_id,
        selected_values={
            "source_iteration_id": source_iteration_id,
            "target_iteration_id": target_iteration_id,
        },
    )
    db.add(operation)
    db.flush()
    return operation.id
