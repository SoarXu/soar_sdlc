from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.bug import Bug
from app.models.iteration import Iteration, IterationProject
from app.models.project import Project
from app.models.relation import ObjectRelation
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.test_case import TestCase
from app.models.test_run import TestRun
from app.models.user import User
from app.services.current_handler_service import ensure_work_item_action
from app.services.business_component_service import (
    attach_work_item_components,
    replace_work_item_components,
    resolve_primary_component,
    work_item_component_ids,
)
from app.services.iteration_service import ensure_iteration_assignment_mutable
from app.services.project_permission_service import (
    can_admin_action,
    ensure_authenticated,
    ensure_work_item_create_permission,
    ensure_workflow_fields_not_updated,
    is_project_member,
    visible_project_ids,
)
from app.services.lifecycle_service import project_lifecycle_phase, requirement_lifecycle_phase
from app.services.iteration_assignment_service import resolve_work_item_iteration
from app.services.status_operation_service import list_status_operations
from app.services.workflow_state_service import initial_work_item_workflow_values
from app.services.workflow_state_query_service import is_terminal_state
from app.services.work_item_iteration_history_service import move_work_item_to_iteration
from app.services.task_hierarchy_service import (
    get_locked_active_task,
    list_direct_children,
    synchronize_task_tree_scope,
    validate_child_parent,
)
from app.views.task_view import LinkedTaskCreate, TaskCreate, TaskUpdate


LINKED_SOURCE_MODELS = {
    "requirement": Requirement,
    "bug": Bug,
    "test_case": TestCase,
    "test_run": TestRun,
}
LINKED_TASK_TYPES = {
    "requirement": "requirement_implementation",
    "bug": "bug_fix",
    "test_case": "test_support",
    "test_run": "test_support",
}


def list_tasks(db: Session, actor) -> list[Task]:
    tasks = db.query(Task).filter(
        Task.deleted == 0, Task.project_id.in_(visible_project_ids(db, actor))
    ).order_by(Task.id.desc()).all()
    for task in tasks:
        _attach_task_sources(db, task)
        attach_work_item_components(db, "task", task)
    _attach_task_hierarchy_metadata(db, tasks)
    return tasks


def get_task(db: Session, task_id: int) -> Task:
    task = _get_active_task(db, task_id)
    _attach_task_sources(db, task)
    attach_work_item_components(db, "task", task)
    _attach_task_hierarchy_metadata(db, [task])
    return task


def list_task_children(db: Session, task_id: int, page: int, page_size: int) -> dict:
    parent = _get_active_task(db, task_id)
    children_query = (
        db.query(Task)
        .filter(Task.parent_task_id == parent.id, Task.deleted == 0)
        .order_by(Task.id.asc())
    )
    total = children_query.count()
    children = children_query.offset((page - 1) * page_size).limit(page_size).all()
    for child in children:
        _attach_task_sources(db, child)
        attach_work_item_components(db, "task", child)
    _attach_task_hierarchy_metadata(db, children)
    return {"items": children, "total": total, "page": page, "page_size": page_size}


def create_task(db: Session, payload: TaskCreate, actor: User | None) -> Task:
    ensure_authenticated(actor)
    data = payload.model_dump()
    primary_component_id = data.pop("primary_component_id", None)
    related_component_ids = data.pop("related_component_ids", [])
    parent = None
    if data.get("parent_task_id") is not None:
        parent = get_locked_active_task(db, data["parent_task_id"])
        ensure_work_item_create_permission(db, parent.project_id, actor)
        validate_child_parent(parent)
        data["project_id"] = parent.project_id
        data["requirement_id"] = parent.requirement_id
        data["iteration_id"] = parent.iteration_id
    else:
        ensure_work_item_create_permission(db, data["project_id"], actor)
    requirement = None
    if data.get("requirement_id"):
        requirement = db.query(Requirement).filter(
            Requirement.id == data["requirement_id"], Requirement.deleted == 0
        ).first()
        if requirement:
            if requirement.project_id != data["project_id"]:
                ensure_work_item_create_permission(db, requirement.project_id, actor)
            data["iteration_id"] = requirement.iteration_id
    if not requirement and parent is None:
        data["iteration_id"] = resolve_work_item_iteration(
            db, data["project_id"], data.get("iteration_id")
        )
    if primary_component_id is None and requirement:
        primary_component_id, inherited_related_component_ids = work_item_component_ids(
            db, "requirement", requirement.id
        )
        if not related_component_ids:
            related_component_ids = inherited_related_component_ids
    ensure_iteration_assignment_mutable(db, None, data.get("iteration_id"))
    _ensure_task_iteration_scope(db, data.get("project_id"), data.get("iteration_id"))
    data["task_type"] = _resolved_task_type(data.get("task_type"), data.get("requirement_id"))
    data["creator_id"] = actor.id
    data["lifecycle_phase"] = (
        requirement_lifecycle_phase(db, data.get("requirement_id"))
        or project_lifecycle_phase(db, data.get("project_id"))
    )
    primary_component = resolve_primary_component(db, data["project_id"], primary_component_id)
    if primary_component:
        data["source_project_id"] = primary_component.source_project_id
    data.update(initial_work_item_workflow_values(
        db,
        "task",
        data.get("project_id"),
        data.get("owner_id"),
        data.get("iteration_id"),
        primary_component_id,
    ))
    task = Task(**data)
    db.add(task)
    db.flush()
    replace_work_item_components(
        db, "task", task.id, task.project_id, primary_component_id, related_component_ids
    )
    if task.iteration_id:
        move_work_item_to_iteration(db, task, task.iteration_id, actor_id=actor.id, reason="created")
    db.commit()
    db.refresh(task)
    attach_work_item_components(db, "task", task)
    _attach_task_hierarchy_metadata(db, [task])
    return task


def create_linked_task(db: Session, payload: LinkedTaskCreate, actor: User | None) -> Task:
    ensure_authenticated(actor)
    source = _linked_source(db, payload.source_type, payload.source_id)
    project_id = getattr(source, "project_id", None)
    if not project_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Linked source has no project")
    project = db.query(Project).filter(Project.id == project_id, Project.deleted == 0).first()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Linked source project not found")
    if is_terminal_state(project):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Project is closed")
    inherited_iteration_id = resolve_work_item_iteration(
        db,
        project_id,
        None,
        source_iteration_id=getattr(source, "iteration_id", None),
        strict_source_iteration=True,
    )
    ensure_iteration_assignment_mutable(db, None, inherited_iteration_id)
    _ensure_task_iteration_scope(db, project_id, inherited_iteration_id)

    inherited_owner_id = _linked_source_owner_id(payload.source_type, source)
    if actor.id != inherited_owner_id and not can_admin_action(db, project_id, actor.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only source handler or project administrator can create linked tasks")
    expected_task_type = LINKED_TASK_TYPES[payload.source_type]
    if payload.task_type and payload.task_type != expected_task_type:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Task branch conflicts with linked source type")

    final_owner_id = payload.owner_id if payload.owner_id is not None else inherited_owner_id
    owner_overridden = final_owner_id != inherited_owner_id
    if owner_overridden:
        if not can_admin_action(db, project_id, actor.id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only project administrators can override linked task handler")
        if not payload.override_reason:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Handler override reason is required")
        if final_owner_id and not is_project_member(db, project_id, final_owner_id):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Selected handler is not a project member")

    workflow_values = initial_work_item_workflow_values(
        db,
        "task",
        project_id,
        final_owner_id,
        inherited_iteration_id,
    )
    task = Task(
        project_id=project_id,
        source_project_id=getattr(source, "source_project_id", None),
        iteration_id=inherited_iteration_id,
        requirement_id=source.id if payload.source_type == "requirement" else None,
        title=payload.title,
        task_type=expected_task_type,
        priority=payload.priority,
        owner_id=final_owner_id,
        due_date=payload.due_date,
        **workflow_values,
        description=payload.description,
        lifecycle_phase=getattr(source, "lifecycle_phase", None) or project_lifecycle_phase(db, project_id),
        source_requirement_review_status=getattr(source, "review_status", None),
        creator_id=actor.id,
    )
    db.add(task)
    db.flush()
    if task.iteration_id:
        move_work_item_to_iteration(db, task, task.iteration_id, actor_id=actor.id, reason="linked_task_created")
    db.add(
        ObjectRelation(
            source_type=payload.source_type,
            source_id=payload.source_id,
            target_type="task",
            target_id=task.id,
            relation_type="linked_task",
            creator_id=actor.id,
        )
    )
    db.add(
        AuditLog(
            actor_id=actor.id,
            action="create_linked_task",
            object_type="task",
            object_id=task.id,
            before_data={"source_type": payload.source_type, "source_id": payload.source_id},
            after_data={
                "creator_id": actor.id,
                "inherited_owner_id": inherited_owner_id,
                "final_owner_id": final_owner_id,
                "owner_overridden": owner_overridden,
                "override_reason": payload.override_reason,
                "task_type": expected_task_type,
            },
        )
    )
    db.commit()
    db.refresh(task)
    _attach_task_sources(db, task)
    return task


def linked_task_summaries(db: Session, source_type: str, source_id: int) -> list[dict]:
    task_ids = {
        relation.target_id
        for relation in db.query(ObjectRelation).filter(
            ObjectRelation.source_type == source_type,
            ObjectRelation.source_id == source_id,
            ObjectRelation.target_type == "task",
            ObjectRelation.relation_type == "linked_task",
        )
    }
    if source_type == "bug":
        bug = db.query(Bug).filter(Bug.id == source_id, Bug.deleted == 0).first()
        if bug and bug.task_id:
            task_ids.add(bug.task_id)
    if not task_ids:
        return []
    tasks = db.query(Task).filter(Task.id.in_(task_ids), Task.deleted == 0).order_by(Task.id.asc()).all()
    return [
        {
            "id": task.id,
            "title": task.title,
            "task_type": task.task_type,
            "status_name": task.status_name,
            "owner_id": task.owner_id,
        }
        for task in tasks
    ]


def update_task(db: Session, task_id: int, payload: TaskUpdate, actor: User | None) -> Task:
    ensure_authenticated(actor)
    actor_id = actor.id
    task = _get_active_task(db, task_id)
    ensure_iteration_assignment_mutable(db, task.iteration_id, task.iteration_id)
    ensure_work_item_action(db, task, actor_id, "task")
    ensure_workflow_fields_not_updated(payload.model_fields_set)
    _ensure_project_editable_for_task(db, task)
    data = payload.model_dump(exclude_unset=True)
    data.pop("status", None)
    _ensure_child_task_scope_immutable(task, data)
    target_project_id = data.get("project_id", task.project_id)
    should_resolve_iteration = "iteration_id" in data or (
        "requirement_id" in data and data.get("requirement_id") is not None
    )
    target_requirement_id = data.get("requirement_id", task.requirement_id)
    requirement = None
    if target_requirement_id:
        requirement = db.query(Requirement).filter(
            Requirement.id == target_requirement_id, Requirement.deleted == 0
        ).first()
        if not requirement:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requirement not found")
        target_project_id = requirement.project_id
        data["project_id"] = target_project_id
        if "iteration_id" in data and data["iteration_id"] != requirement.iteration_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "TASK_REQUIREMENT_SCOPE_MISMATCH",
                    "message": "关联需求的任务必须与需求保持同项目、同迭代。",
                },
            )
        data["iteration_id"] = requirement.iteration_id
        should_resolve_iteration = True
    if target_project_id != task.project_id:
        ensure_work_item_create_permission(db, target_project_id, actor)
    if should_resolve_iteration:
        source_iteration_id = None
        if requirement:
            source_iteration_id = requirement.iteration_id
        data["iteration_id"] = resolve_work_item_iteration(
            db,
            target_project_id,
            data.get("iteration_id") if "iteration_id" in data else None,
            source_iteration_id=source_iteration_id,
        )
    target_iteration_id = data.get("iteration_id", task.iteration_id)
    ensure_iteration_assignment_mutable(db, task.iteration_id, target_iteration_id)
    _ensure_task_iteration_scope(db, target_project_id, target_iteration_id)
    before_data, after_data = _task_change_data(task, data)
    scope_changed = any(
        (field == "project_id" and target_project_id != task.project_id)
        or (field == "requirement_id" and target_requirement_id != task.requirement_id)
        or (field == "iteration_id" and target_iteration_id != task.iteration_id)
        for field in ("project_id", "requirement_id", "iteration_id")
    )
    if scope_changed:
        synchronize_task_tree_scope(
            db,
            task,
            project_id=target_project_id,
            requirement_id=target_requirement_id,
            iteration_id=target_iteration_id,
            actor_id=actor_id,
            reason="updated",
        )
        for field in ("project_id", "requirement_id", "iteration_id"):
            data.pop(field, None)
    for field, value in data.items():
        setattr(task, field, value)
    if before_data:
        db.add(
            AuditLog(
                actor_id=actor_id,
                action="update",
                object_type="task",
                object_id=task.id,
                before_data=before_data,
                after_data=after_data,
            )
        )
    db.commit()
    db.refresh(task)
    return task


def list_task_status_operations(db: Session, task_id: int) -> list[dict]:
    _get_active_task(db, task_id)
    return list_status_operations(db, "task", task_id)


def list_task_audit_logs(db: Session, task_id: int) -> list[dict]:
    _get_active_task(db, task_id)
    logs = (
        db.query(AuditLog)
        .filter(AuditLog.object_type == "task", AuditLog.object_id == task_id)
        .order_by(AuditLog.create_time.desc(), AuditLog.id.desc())
        .all()
    )
    return _audit_logs_with_actor_names(db, logs)


def delete_task(db: Session, task_id: int) -> None:
    task = _get_active_task(db, task_id)
    ensure_iteration_assignment_mutable(db, task.iteration_id, task.iteration_id)
    _ensure_project_editable_for_task(db, task)
    if list_direct_children(db, task.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_HAS_ACTIVE_CHILDREN",
                "message": "存在未删除的子任务，当前任务无法删除。",
            },
        )
    task.deleted = 1
    task.delete_time = datetime.now()
    db.commit()


def _get_active_task(db: Session, task_id: int) -> Task:
    task = db.query(Task).filter(Task.id == task_id, Task.deleted == 0).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


def _ensure_child_task_scope_immutable(task: Task, data: dict) -> None:
    if not task.parent_task_id:
        return
    scope_fields = ("project_id", "requirement_id", "iteration_id")
    if any(field in data and data[field] != getattr(task, field) for field in scope_fields):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CHILD_TASK_SCOPE_IMMUTABLE",
                "message": "子任务的项目、需求和迭代由父任务统一管理。",
            },
        )


def _ensure_task_iteration_scope(db: Session, project_id: int | None, iteration_id: int | None) -> None:
    if not project_id or not iteration_id:
        return
    iteration = db.query(Iteration).filter(Iteration.id == iteration_id, Iteration.deleted == 0).first()
    if not iteration:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Iteration not found")
    project_ids = {
        item.project_id
        for item in db.query(IterationProject).filter(IterationProject.iteration_id == iteration_id).all()
    }
    scoped_project_ids = set(project_ids)
    for iteration_project_id in project_ids:
        scoped_project_ids.update(_collect_descendant_project_ids(db, iteration_project_id))
    if project_id not in scoped_project_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Task is outside iteration scope")


def _collect_descendant_project_ids(db: Session, project_id: int) -> set[int]:
    children = db.query(Project).filter(Project.parent_id == project_id, Project.deleted == 0).all()
    result = {child.id for child in children}
    for child in children:
        result.update(_collect_descendant_project_ids(db, child.id))
    return result


def _linked_source(db: Session, source_type: str, source_id: int):
    model = LINKED_SOURCE_MODELS.get(source_type)
    if not model:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unsupported linked source type")
    filters = [model.id == source_id]
    if hasattr(model, "deleted"):
        filters.append(model.deleted == 0)
    source = db.query(model).filter(*filters).first()
    if not source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Linked source not found")
    return source


def _linked_source_owner_id(source_type: str, source) -> int | None:
    if source_type in {"requirement", "bug"}:
        return source.owner_id
    if source_type == "test_case":
        return source.default_tester_id
    if source_type == "test_run":
        return source.test_owner_id
    return None


def _attach_task_sources(db: Session, task: Task) -> None:
    relations = (
        db.query(ObjectRelation)
        .filter(
            ObjectRelation.target_type == "task",
            ObjectRelation.target_id == task.id,
            ObjectRelation.relation_type == "linked_task",
        )
        .order_by(ObjectRelation.id.asc())
        .all()
    )
    task.source_relations = [
        {
            "source_type": relation.source_type,
            "source_id": relation.source_id,
            "relation_type": relation.relation_type,
        }
        for relation in relations
    ]


def _attach_task_hierarchy_metadata(db: Session, tasks: list[Task]) -> None:
    task_ids = [task.id for task in tasks]
    if not task_ids:
        return
    child_counts = dict(
        db.query(Task.parent_task_id, func.count(Task.id))
        .filter(Task.parent_task_id.in_(task_ids), Task.deleted == 0)
        .group_by(Task.parent_task_id)
        .all()
    )
    for task in tasks:
        task.direct_child_count = int(child_counts.get(task.id, 0))


def _initial_task_status(owner_id: int | None) -> str:
    return "in_processing" if owner_id else "pending_assignment"


def _resolved_task_type(task_type: str | None, requirement_id: int | None) -> str:
    if requirement_id:
        if task_type and task_type != "requirement_implementation":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Requirement-linked tasks must use requirement_implementation",
            )
        return "requirement_implementation"
    return task_type or "standalone_operation"


def _task_change_data(task: Task, data: dict) -> tuple[dict, dict]:
    before_data = {}
    after_data = {}
    for field, new_value in data.items():
        old_value = getattr(task, field)
        old_normalized = _audit_value(old_value)
        new_normalized = _audit_value(new_value)
        if old_normalized != new_normalized:
            before_data[field] = old_normalized
            after_data[field] = new_normalized
    return before_data, after_data


def _audit_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _audit_logs_with_actor_names(db: Session, logs: list[AuditLog]) -> list[dict]:
    actor_ids = {log.actor_id for log in logs if log.actor_id}
    users = {}
    if actor_ids:
        users = {user.id: user.full_name for user in db.query(User).filter(User.id.in_(actor_ids)).all()}
    return [
        {
            "id": log.id,
            "actor_id": log.actor_id,
            "actor_name": users.get(log.actor_id) if log.actor_id else None,
            "action": log.action,
            "object_type": log.object_type,
            "object_id": log.object_id,
            "before_data": log.before_data,
            "after_data": log.after_data,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "create_time": log.create_time,
        }
        for log in logs
    ]


def _ensure_project_editable_for_task(db: Session, task: Task) -> None:
    project = db.query(Project).filter(Project.id == task.project_id, Project.deleted == 0).first()
    if project and is_terminal_state(project):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Project is closed")
