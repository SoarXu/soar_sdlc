from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.api_error_contract import normalize_http_exception_detail
from app.models.audit_log import AuditLog
from app.services.business_component_service import (
    active_primary_component_members,
    active_primary_component_member_roles,
    prime_component_runtime_cache,
    replace_work_item_components,
    resolve_component_transition_route,
)
from app.models.business_component import BusinessComponent, WorkflowMigrationLog
from app.models.assignee_rule_config import AssigneeRuleConfig
from app.models.bug import Bug
from app.models.iteration import Iteration, IterationProject
from app.models.notification import Notification
from app.models.program import Program
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.relation import ObjectRelation
from app.models.requirement import Requirement
from app.models.status_operation import StatusOperationLog
from app.models.task import Task
from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.models.work_item_iteration_history import WorkItemIterationHistory
from app.models.workflow_definition import WorkflowDefinition, WorkflowState, WorkflowTransition, WorkflowTransitionRole
from app.services.default_workflow_template_service import ensure_default_workflow_templates
from app.services.bug_type_service import bug_type_options, get_enabled_bug_type
from app.services.project_permission_service import (
    can_admin_action,
    can_govern_project,
    can_manage_iteration,
    can_view_project_work_items,
    ensure_authenticated,
    is_project_member,
    is_project_owner,
    is_system_admin,
    project_member_role_ids,
)
from app.services.iteration_assignment_service import fallback_iteration_for_project
from app.services.role_capability_service import role_ids_for_capabilities
from app.services.status_operation_service import create_status_operation
from app.services.iteration_completion_snapshot_service import create_completion_snapshot
from app.services.iteration_service import (
    ensure_delivery_iteration,
    ensure_iteration_mutable,
    is_iteration_active,
    iteration_scoped_project_ids,
    lock_iterations_for_mutation,
)
from app.services.work_item_iteration_history_service import move_work_item_to_iteration
from app.services.workflow_state_query_service import current_state_name, is_terminal_state
from app.services.workflow_state_service import initial_workflow_values, state_for_role
from app.services.workflow_runtime_cache import cached_runtime_value, prime_runtime_values, workflow_runtime_batch_cache
from app.views.status_operation_view import StatusOperationCreate
from app.views.workflow_runtime_view import (
    WorkflowBulkAssignmentRead,
    WorkflowBulkAssignmentRequest,
    WorkflowBulkClaimRead,
    WorkflowBulkClaimRequest,
    WorkflowTransitionActionRead,
    WorkflowTransitionBatchRead,
    WorkflowTransitionBatchRequest,
    WorkflowTransitionBatchResultItem,
    WorkflowTransitionExecuteRead,
    WorkflowTransitionExecuteRequest,
)


MODEL_BY_TYPE = {
    "requirement": Requirement,
    "task": Task,
    "bug": Bug,
    "iteration": Iteration,
    "project": Project,
}

SUPPORTED_VALIDATOR_TYPES = {
    "bug_close_gate", "requirement_terminal_gate", "task_descendants_terminal_gate", "iteration_terminal_gate", "project_close_gate",
}
SUPPORTED_AUTOMATION_TYPES = {"notification", "system_action"}
TRANSITION_LOCK_RETRY_LIMIT = 3
BUG_CLASSIFICATION_ACTIONS = {"confirm_bug_type", "reclassify_bug_type"}
BUG_CLASSIFICATION_NOTE_LIMIT = 1000


def list_available_transitions(
    db: Session,
    object_type: str,
    object_id: int,
    actor: User | None,
    *,
    prepare_templates: bool = True,
) -> list[WorkflowTransitionActionRead]:
    if prepare_templates:
        ensure_default_workflow_templates(db)
    item = _get_item(db, object_type, object_id)
    bug_iteration_active = object_type != "bug" or _bug_iteration_is_active(db, item)
    definition_context = _resolve_definition_context(db, object_type, item)
    if not definition_context:
        return []
    definition, current_state = definition_context
    query = db.query(WorkflowTransition).filter(
        WorkflowTransition.definition_id == definition.id,
        WorkflowTransition.enabled == True,  # noqa: E712
    )
    query = query.filter(WorkflowTransition.from_state_id == current_state.id)
    transitions = cached_runtime_value(
        db,
        "available_transitions",
        (definition.id, current_state.id),
        lambda: query.order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc()).all(),
    )
    result = []
    for transition in transitions:
        if not bug_iteration_active and not _is_allowed_inactive_bug_transition(current_state, transition):
            continue
        if _is_system_action(transition):
            continue
        if not _matches_transition_condition(item, transition):
            continue
        if not _can_see_transition(db, object_type, item, transition, actor):
            continue
        transition_read = _transition_read(db, item, transition, actor)
        if object_type == "bug" and transition.action_key == "activate":
            transition_read = _bug_activation_transition_read(db, item, transition, transition_read)
        result.append(transition_read)
    return result


def batch_available_transitions(
    db: Session,
    payload: WorkflowTransitionBatchRequest,
    actor: User | None,
) -> WorkflowTransitionBatchRead:
    ensure_default_workflow_templates(db)
    with workflow_runtime_batch_cache(db):
        _prime_batch_available_transitions(db, payload, actor)
        results = []
        for item in payload.items:
            try:
                transitions = list_available_transitions(
                    db, item.object_type, item.id, actor, prepare_templates=False,
                )
            except HTTPException as exc:
                if exc.status_code not in {status.HTTP_404_NOT_FOUND, status.HTTP_409_CONFLICT}:
                    raise
                results.append(WorkflowTransitionBatchResultItem(
                    object_type=item.object_type, id=item.id,
                    error=normalize_http_exception_detail(exc),
                ))
            else:
                results.append(WorkflowTransitionBatchResultItem(
                    object_type=item.object_type, id=item.id, transitions=transitions,
                ))
        return WorkflowTransitionBatchRead(items=results)


def _prime_batch_available_transitions(
    db: Session,
    payload: WorkflowTransitionBatchRequest,
    actor: User | None,
) -> None:
    if not hasattr(db, "query"):
        return
    grouped_ids: dict[str, list[int]] = {}
    for request_item in payload.items:
        if request_item.object_type not in MODEL_BY_TYPE:
            continue
        grouped_ids.setdefault(request_item.object_type, []).append(request_item.id)
    items: list[tuple[str, object]] = []
    for object_type, object_ids in grouped_ids.items():
        model = MODEL_BY_TYPE[object_type]
        loaded = db.query(model).filter(model.id.in_(set(object_ids)), getattr(model, "deleted", 0) == 0).all()
        loaded_by_id = {item.id: item for item in loaded}
        prime_runtime_values(db, "items", {(object_type, item_id): loaded_by_id.get(item_id) for item_id in set(object_ids)})
        items.extend((object_type, item) for item in loaded)
    definition_keys = {(object_type, item.workflow_definition_id) for object_type, item in items}
    definition_ids = {definition_id for _object_type, definition_id in definition_keys}
    definitions = db.query(WorkflowDefinition).filter(WorkflowDefinition.id.in_(definition_ids)).all() if definition_ids else []
    definition_by_id = {definition.id: definition for definition in definitions}
    prime_runtime_values(db, "definitions", {
        key: definition_by_id.get(key[1]) if definition_by_id.get(key[1]) and definition_by_id[key[1]].object_type == key[0] else None
        for key in definition_keys
    })
    state_keys = {(item.workflow_definition_id, item.current_state_id) for _object_type, item in items}
    state_ids = {state_id for _definition_id, state_id in state_keys}
    states = db.query(WorkflowState).filter(WorkflowState.id.in_(state_ids)).all() if state_ids else []
    state_by_id = {state.id: state for state in states}
    prime_runtime_values(db, "states", {
        key: state_by_id.get(key[1]) if state_by_id.get(key[1]) and state_by_id[key[1]].definition_id == key[0] else None
        for key in state_keys
    })
    transitions = db.query(WorkflowTransition).filter(
        WorkflowTransition.definition_id.in_(definition_ids),
        WorkflowTransition.from_state_id.in_(state_ids),
        WorkflowTransition.enabled.is_(True),
    ).order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc()).all() if definition_ids and state_ids else []
    transitions_by_state = {key: [] for key in state_keys}
    for transition in transitions:
        transitions_by_state.setdefault((transition.definition_id, transition.from_state_id), []).append(transition)
    prime_runtime_values(db, "available_transitions", transitions_by_state)
    iteration_items = {item.id: item for object_type, item in items if object_type == "iteration"}
    iteration_project_rows = db.query(IterationProject).filter(
        IterationProject.iteration_id.in_(iteration_items)
    ).order_by(IterationProject.iteration_id.asc(), IterationProject.id.asc()).all() if iteration_items else []
    iteration_projects = {iteration_id: [] for iteration_id in iteration_items}
    for row in iteration_project_rows:
        iteration_projects.setdefault(row.iteration_id, []).append(row.project_id)
    prime_runtime_values(db, "iterations", iteration_items)
    prime_runtime_values(db, "iteration_project_ids", iteration_projects)
    prime_runtime_values(db, "item_project_id", {
        ("iteration", iteration_id): project_ids[0] if project_ids else None
        for iteration_id, project_ids in iteration_projects.items()
    })
    project_ids = {
        getattr(item, "source_project_id", None) or getattr(item, "project_id", None) or (item.id if object_type == "project" else None)
        for object_type, item in items
    } | {project_id for project_ids in iteration_projects.values() for project_id in project_ids}
    project_ids.discard(None)
    projects = db.query(Project).filter(Project.id.in_(project_ids), Project.deleted == 0).all() if project_ids else []
    project_by_id = {project.id: project for project in projects}
    prime_runtime_values(db, "projects", project_by_id)
    if actor:
        prime_runtime_values(db, "system_admin", {actor.id: bool(actor.is_system_admin)})
        memberships = db.query(ProjectMember).filter(
            ProjectMember.project_id.in_(project_ids),
            ProjectMember.user_id == actor.id,
        ).all() if project_ids else []
        membership_roles_by_project = {project_id: set() for project_id in project_ids}
        for member in memberships:
            membership_roles_by_project.setdefault(member.project_id, set()).add(member.role_id)
        owner_role_ids = role_ids_for_capabilities(db, {"project_owner"})
        prime_runtime_values(db, "project_member", {
            (project_id, actor.id): bool(membership_roles_by_project.get(project_id))
            for project_id in project_ids
        })
        prime_runtime_values(db, "project_member_role_ids", {
            (project_id, actor.id): membership_roles_by_project.get(project_id, set())
            for project_id in project_ids
        })
        prime_runtime_values(db, "project_owner", {
            (project_id, actor.id): bool(
                project_by_id.get(project_id) and project_by_id[project_id].owner_id == actor.id
                or membership_roles_by_project.get(project_id, set()) & owner_role_ids
            )
            for project_id in project_ids
        })
    transition_ids = {transition.id for transition in transitions}
    role_rows = db.query(WorkflowTransitionRole).filter(WorkflowTransitionRole.transition_id.in_(transition_ids)).order_by(
        WorkflowTransitionRole.sort_order.asc(), WorkflowTransitionRole.id.asc()
    ).all() if transition_ids else []
    transition_roles = {(transition_id, purpose): [] for transition_id in transition_ids for purpose in ("allowed", "target", "fallback")}
    for role_row in role_rows:
        transition_roles.setdefault((role_row.transition_id, role_row.purpose), []).append(role_row.role_id)
    prime_runtime_values(db, "transition_role_ids", transition_roles)
    prime_component_runtime_cache(db, items, transitions, actor.id if actor else None)


def execute_transition(
    db: Session,
    object_type: str,
    object_id: int,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
):
    ensure_authenticated(actor)
    ensure_default_workflow_templates(db)
    item = _get_item_for_execution(db, object_type, object_id, request)
    if object_type == "iteration":
        ensure_delivery_iteration(item)
    return _execute_transition(db, object_type, item, request, actor, commit=True)


def execute_bulk_assignment(
    db: Session,
    payload: WorkflowBulkAssignmentRequest,
    actor: User | None,
) -> WorkflowBulkAssignmentRead:
    ensure_authenticated(actor)
    ensure_default_workflow_templates(db)
    if payload.object_type not in {"requirement", "task", "bug"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported bulk assignment object type")
    if len({item.id for item in payload.items}) != len(payload.items):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Duplicate bulk assignment item")

    prepared: list[tuple[object, WorkflowTransitionExecuteRequest]] = []
    for batch_item in payload.items:
        item = _get_item(db, payload.object_type, batch_item.id)
        if _project_id_for_item(db, payload.object_type, item) != payload.project_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bulk assignment items must belong to one project")
        request = WorkflowTransitionExecuteRequest(
            transition_id=batch_item.transition_id,
            next_owner_id=payload.next_owner_id,
            delegate_reason=payload.delegate_reason,
        )
        transition, _ = _get_executable_transition(db, payload.object_type, item, request.transition_id)
        _ensure_supported_runtime_configuration(transition)
        _ensure_can_execute(db, payload.object_type, item, transition, actor, request)
        metadata = _bulk_assignment_metadata(db, item, transition, actor)
        if not metadata["supported"]:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Workflow transition does not support bulk assignment")
        if payload.next_owner_id not in metadata["eligible_assignee_ids"]:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Next handler is not allowed for bulk assignment")
        if metadata["requires_delegate_reason"] and not (payload.delegate_reason or "").strip():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Delegate reason is required")
        prepared.append((item, request))

    try:
        results = [
            _execute_transition(db, payload.object_type, item, request, actor, commit=False)
            for item, request in prepared
        ]
        db.commit()
    except Exception:
        db.rollback()
        raise
    return WorkflowBulkAssignmentRead(
        object_type=payload.object_type,
        project_id=payload.project_id,
        next_owner_id=payload.next_owner_id,
        completed_count=len(results),
        completed_item_ids=[result.id for result in results],
    )


def execute_bulk_claim(
    db: Session,
    payload: WorkflowBulkClaimRequest,
    actor: User | None,
) -> WorkflowBulkClaimRead:
    ensure_authenticated(actor)
    ensure_default_workflow_templates(db)
    if payload.object_type not in {"requirement", "task", "bug"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported bulk claim object type")
    if len({item.id for item in payload.items}) != len(payload.items):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Duplicate bulk claim item")

    prepared: list[tuple[object, WorkflowTransitionExecuteRequest]] = []
    for batch_item in payload.items:
        item = _get_item(db, payload.object_type, batch_item.id)
        if _project_id_for_item(db, payload.object_type, item) != payload.project_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bulk claim items must belong to one project")
        transition, _ = _get_executable_transition(db, payload.object_type, item, batch_item.transition_id)
        _ensure_supported_runtime_configuration(transition)
        if transition.action_key != "claim":
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bulk claim requires claim transitions")
        request = WorkflowTransitionExecuteRequest(transition_id=batch_item.transition_id)
        _ensure_can_execute(db, payload.object_type, item, transition, actor, request)
        metadata = _bulk_claim_metadata(db, item, transition, actor)
        if not metadata["supported"]:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Workflow transition does not support bulk claim")
        prepared.append((item, request))

    try:
        results = [
            _execute_transition(db, payload.object_type, item, request, actor, commit=False)
            for item, request in prepared
        ]
        db.commit()
    except Exception:
        db.rollback()
        raise
    return WorkflowBulkClaimRead(
        object_type=payload.object_type,
        project_id=payload.project_id,
        claimant_id=actor.id,
        completed_count=len(results),
        completed_item_ids=[result.id for result in results],
    )


def _execute_transition(
    db: Session,
    object_type: str,
    item,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    *,
    commit: bool,
    allow_system_action: bool = False,
    inherit_parent_permission: bool = False,
):
    transition_context = _get_executable_transition(db, object_type, item, request.transition_id)
    transition, current_state = transition_context
    _ensure_supported_runtime_configuration(transition)
    from_status = current_state.status_name
    _ensure_can_execute(
        db,
        object_type,
        item,
        transition,
        actor,
        request,
        allow_system_action=allow_system_action,
        inherit_parent_permission=inherit_parent_permission,
    )
    if (transition.ui_config or {}).get("command_type"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Non-status command must use its dedicated endpoint")

    delegated = object_type != "project" and _is_delegated(db, item, actor, transition=transition)
    delegated_owner = _owner_user(db, getattr(item, "owner_id", None)) if delegated else None
    original_owner_id = getattr(item, "owner_id", None)
    selected_values = _selected_values(request)
    default_target_state, resolved_target_state = _resolve_target_states(
        db,
        object_type,
        item,
        transition,
        request,
        actor,
        selected_values,
    )
    default_target_status = default_target_state.status_name
    resolved_target_status = resolved_target_state.status_name
    if object_type == "bug" and transition.action_key in BUG_CLASSIFICATION_ACTIONS:
        direct = resolved_target_state.id in _bug_verification_state_ids(db, transition.definition_id)
        note = _classification_note(request.payload, transition.action_key, direct)
        selected_values.update(
            old_bug_type=item.bug_type,
            new_bug_type=selected_values.get("bug_type"),
            old_status=from_status,
            default_target_status=default_target_status,
            resolved_target_status=resolved_target_status,
            direct_to_verification=direct,
            classification_note=note,
        )
    _apply_domain_payload(db, object_type, item, transition, request, actor, selected_values)
    handler_routing = None
    is_bug_activation = object_type == "bug" and transition.action_key == "activate"
    if is_bug_activation:
        # Activation can move to another project/workflow and iteration. Resolve
        # its owner against the repair state there, then choose the final state.
        context = getattr(item, "_maintenance_activation_context", None)
        definition_id = context["workflow_values"]["workflow_definition_id"] if context else transition.definition_id
        repair_state = state_for_role(db, definition_id, "active_work")
        item.workflow_definition_id = definition_id
        item.current_state_id = repair_state.id
        handler_routing = _next_owner_resolution(db, object_type, item, transition, request, actor, transition.action_key)
        final_owner_id = handler_routing["final_owner_id"]
        if final_owner_id is not None:
            _ensure_reactivation_handler_eligible(db, item, final_owner_id)
        elif not _transition_allows_unassigned(transition):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail={"code": "UNASSIGNED_NOT_ALLOWED", "message": "Please select an eligible handler"})
        resolved_target_state = repair_state if final_owner_id is not None else state_for_role(db, definition_id, "unassigned")
        resolved_target_status = resolved_target_state.status_name
        item.current_state_id = resolved_target_state.id
        if context:
            context["workflow_values"]["current_state_id"] = resolved_target_state.id
    _run_transition_validator(db, object_type, item, transition, resolved_target_state)
    automation_results = _run_transition_automations(
        db,
        transition.trigger_config,
        "trigger",
        object_type,
        item,
        actor,
        None,
        transition,
    )
    if not is_bug_activation:
        item.workflow_definition_id = transition.definition_id
    item.current_state_id = resolved_target_state.id
    if object_type == "iteration" and transition.action_key == "start":
        db.flush()
        _sync_iteration_start_hierarchy(db, item, request, actor)
    handler_routing = handler_routing or _next_owner_resolution(
        db,
        object_type,
        item,
        transition,
        request,
        actor,
        transition.action_key,
    )
    next_owner_id = handler_routing["final_owner_id"]
    if (
        transition.action_key == "submit_confirmation"
        and next_owner_id is None
        and not (transition.handler_rule or {}).get("allow_unassigned_confirmation", False)
    ):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Confirmation handler is required")
    if hasattr(item, "owner_id") and next_owner_id != original_owner_id:
        item.owner_id = next_owner_id
    if object_type == "bug" and transition.action_key == "activate":
        _apply_maintenance_component_workflow(db, item, request, actor, selected_values)
    if handler_routing["source_rule"] != "keep_current" or next_owner_id != original_owner_id:
        selected_values["handler_routing"] = handler_routing
    if object_type == "bug" and transition.action_key == "activate":
        selected_values.update({
            "recommended_owner_id": handler_routing.get("recommended_owner_id"),
            "resolved_default_owner_id": handler_routing.get("resolved_default_owner_id"),
            "original_owner_eligible": handler_routing.get("original_owner_eligible", False),
            "owner_unavailable_reason": handler_routing.get("original_owner_unavailable_reason"),
        })
    next_owner = _owner_user(db, next_owner_id) if next_owner_id else None
    automation_results.extend(
        _run_transition_automations(
            db,
            transition.post_action_config,
            "post_action",
            object_type,
            item,
            actor,
            next_owner_id,
            transition,
        )
    )
    if automation_results:
        selected_values["automation_results"] = automation_results
    status_payload = _status_payload(request)
    if object_type == "project":
        status_payload.delegate_reason = None
    operation = create_status_operation(
        db,
        object_type=object_type,
        object_id=item.id,
        action=transition.action_key,
        from_status=from_status,
        to_status=resolved_target_status,
        workflow_definition_id=item.workflow_definition_id,
        from_state_id=current_state.id,
        to_state_id=resolved_target_state.id,
        from_state_name=current_state.status_name,
        to_state_name=resolved_target_state.status_name,
        payload=status_payload,
        actor_id=actor.id if actor else None,
        actor_name=actor.full_name if actor else None,
        is_delegated=delegated,
        delegated_owner_id=delegated_owner.id if delegated_owner else getattr(item, "owner_id", None) if delegated else None,
        delegated_owner_name=delegated_owner.full_name if delegated_owner else None,
        delegate_reason=request.delegate_reason if object_type != "project" else None,
        selected_values=selected_values,
        default_target_status=default_target_status,
        resolved_target_status=resolved_target_status,
        override_reason=request.override_reason or request.payload.get("override_reason"),
        next_owner_id=next_owner_id,
        next_owner_name=next_owner.full_name if next_owner else None,
    )
    if object_type == "iteration" and transition.action_key in {"complete", "cancel"}:
        db.flush()
        create_completion_snapshot(
            db,
            item,
            action=transition.action_key,
            actor_id=actor.id if actor else None,
            operation_log_id=operation.id,
            ended_at=operation.effective_time,
        )
    if object_type == "bug" and transition.action_key == "activate":
        db.flush()
        _link_reactivation_history_to_operation(db, item.id, selected_values, operation.id)
        db.flush()
        history_ids = [
            row.id for row in db.query(WorkItemIterationHistory.id).filter(
                WorkItemIterationHistory.object_type == "bug",
                WorkItemIterationHistory.object_id == item.id,
                WorkItemIterationHistory.operation_log_id == operation.id,
            ).order_by(WorkItemIterationHistory.id.asc()).all()
        ]
        audit_trail = {
            "source_iteration_id": selected_values.get("source_iteration_id"),
            "target_iteration_id": selected_values.get("target_iteration_id"),
            "history_ids": history_ids,
            "reopen_count": item.reopen_count,
        }
    else:
        audit_trail = None
    if next_owner_id != original_owner_id:
        target_type = (transition.handler_rule or {}).get("target_type", "keep_current")
        operation.reason = operation.reason or request.delegate_reason or transition.action_key
        operation.remark = _append_remark(
            operation.remark,
            f"handler transition ({target_type}): {original_owner_id} -> {next_owner_id}",
        )
    if commit:
        db.commit()
        db.refresh(item)
    else:
        db.flush()
    return WorkflowTransitionExecuteRead(
        object_type=object_type,
        id=item.id,
        workflow_definition_id=item.workflow_definition_id,
        current_state_id=item.current_state_id,
        status_name=resolved_target_state.status_name,
        state_category=resolved_target_state.category,
        owner_id=getattr(item, "owner_id", None),
        default_target_status=default_target_status,
        resolved_target_status=resolved_target_status,
        default_target_state_id=default_target_state.id if default_target_state else None,
        resolved_target_state_id=resolved_target_state.id if resolved_target_state else None,
        selected_values=selected_values,
        override_reason=request.override_reason or request.payload.get("override_reason"),
        operation_log_id=operation.id,
        audit_trail=audit_trail,
    )


def _sync_iteration_start_hierarchy(
    db: Session,
    iteration: Iteration,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
) -> None:
    effective_time = _parse_effective_time(request.payload) or datetime.now()
    project_ids = [
        project_id
        for project_id, in (
            db.query(IterationProject.project_id)
            .filter(IterationProject.iteration_id == iteration.id)
            .order_by(IterationProject.project_id.asc())
            .with_for_update()
            .all()
        )
    ]
    if not project_ids:
        return

    projects = (
        db.query(Project)
        .filter(Project.id.in_(project_ids), Project.deleted == 0)
        .order_by(Project.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    if len(projects) != len(set(project_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Iteration has an unavailable linked project")

    programs = _lock_iteration_program_ancestors(db, projects)
    project_starts: list[tuple[Project, WorkflowTransition]] = []
    for project in projects:
        if is_terminal_state(project):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot start iteration because a linked project is closed")
        if project.current_state.category == "start":
            transition = (
                db.query(WorkflowTransition)
                .filter(
                    WorkflowTransition.definition_id == project.workflow_definition_id,
                    WorkflowTransition.from_state_id == project.current_state_id,
                    WorkflowTransition.action_key == "start",
                    WorkflowTransition.enabled.is_(True),
                )
                .order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc())
                .first()
            )
            if not transition:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot start iteration because a linked project has no start transition",
                )
            project_starts.append((project, transition))

    for program in programs:
        if program.status == "closed":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot start iteration because a parent program is closed")

    sync_payload = dict(request.payload or {})
    sync_payload["effective_time"] = effective_time.isoformat()
    for project, transition in project_starts:
        _execute_transition(
            db,
            "project",
            project,
            WorkflowTransitionExecuteRequest(
                transition_id=transition.id,
                payload=sync_payload,
                selected_values={
                    "source": "iteration_start_sync",
                    "source_iteration_id": iteration.id,
                },
            ),
            actor,
            commit=False,
            inherit_parent_permission=True,
        )

    for program in programs:
        if not program.actual_start_date:
            program.actual_start_date = effective_time.date()
        if program.status != "active":
            program.status = "active"

    _start_waiting_iteration_work_items(db, iteration, sync_payload, actor, request.delegate_reason)


def _start_waiting_iteration_work_items(
    db: Session,
    iteration: Iteration,
    payload: dict[str, Any],
    actor: User | None,
    delegate_reason: str | None,
) -> None:
    for object_type, model in (("requirement", Requirement), ("task", Task), ("bug", Bug)):
        items = (
            db.query(model)
            .join(WorkflowState, WorkflowState.id == model.current_state_id)
            .filter(
                model.deleted == 0,
                model.iteration_id == iteration.id,
                model.owner_id.isnot(None),
                WorkflowState.state_role == "waiting_iteration",
            )
            .order_by(model.id.asc())
            .with_for_update()
            .populate_existing()
            .all()
        )
        for item in items:
            transition = (
                db.query(WorkflowTransition)
                .filter(
                    WorkflowTransition.definition_id == item.workflow_definition_id,
                    WorkflowTransition.from_state_id == item.current_state_id,
                    WorkflowTransition.action_key == "start_iteration",
                    WorkflowTransition.enabled.is_(True),
                )
                .order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc())
                .first()
            )
            if not transition:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "WORKFLOW_ITERATION_START_TRANSITION_MISSING",
                        "message": f"{object_type} workflow has no enabled iteration-start transition",
                        "workflow_definition_id": item.workflow_definition_id,
                        "object_id": item.id,
                    },
                )
            _execute_transition(
                db,
                object_type,
                item,
                WorkflowTransitionExecuteRequest(
                    transition_id=transition.id,
                    payload=payload,
                    delegate_reason=delegate_reason,
                    selected_values={
                        "source": "iteration_start_sync",
                        "source_iteration_id": iteration.id,
                    },
                ),
                actor,
                commit=False,
                allow_system_action=True,
                inherit_parent_permission=True,
            )


def validate_work_item_iteration_move(db: Session, item, target_iteration_id: int | None) -> None:
    """Reject moving an executing work item back to a not-yet-started iteration."""
    if target_iteration_id is None:
        return
    current_state = db.query(WorkflowState).filter(WorkflowState.id == item.current_state_id).first()
    if not current_state or current_state.state_role != "active_work":
        return
    target_iteration = (
        db.query(Iteration)
        .filter(Iteration.id == target_iteration_id, Iteration.deleted == 0)
        .first()
    )
    if target_iteration and not is_iteration_active(db, target_iteration):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "WORK_ITEM_ACTIVE_STATE_CANNOT_MOVE_TO_INACTIVE_ITERATION",
                "message": "执行中的工作项不能直接移动到未开始迭代",
                "object_type": _object_type_for_item(item),
                "object_id": item.id,
                "target_iteration_id": target_iteration_id,
            },
        )


def activate_waiting_work_item_after_iteration_move(
    db: Session,
    item,
    actor_id: int | None,
    reason: str,
) -> None:
    """Use the system transition when a waiting item is moved into an active iteration."""
    iteration_id = getattr(item, "iteration_id", None)
    if iteration_id is None:
        return
    iteration = (
        db.query(Iteration)
        .filter(Iteration.id == iteration_id, Iteration.deleted == 0)
        .first()
    )
    if not iteration or not is_iteration_active(db, iteration):
        return
    current_state = db.query(WorkflowState).filter(WorkflowState.id == item.current_state_id).first()
    if not current_state or current_state.state_role != "waiting_iteration":
        return

    object_type = _object_type_for_item(item)
    transition = (
        db.query(WorkflowTransition)
        .filter(
            WorkflowTransition.definition_id == item.workflow_definition_id,
            WorkflowTransition.from_state_id == item.current_state_id,
            WorkflowTransition.action_key == "start_iteration",
            WorkflowTransition.enabled.is_(True),
        )
        .order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc())
        .first()
    )
    if not transition:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "WORKFLOW_ITERATION_START_TRANSITION_MISSING",
                "message": f"{object_type} workflow has no enabled iteration-start transition",
                "workflow_definition_id": item.workflow_definition_id,
                "object_id": item.id,
            },
        )

    actor = _owner_user(db, actor_id)
    _execute_transition(
        db,
        object_type,
        item,
        WorkflowTransitionExecuteRequest(
            transition_id=transition.id,
            selected_values={
                "source": "iteration_move_sync",
                "source_iteration_move_reason": reason,
                "target_iteration_id": iteration.id,
            },
        ),
        actor,
        commit=False,
        allow_system_action=True,
        inherit_parent_permission=True,
    )


def _lock_iteration_program_ancestors(db: Session, projects: list[Project]) -> list[Program]:
    programs_by_id: dict[int, Program] = {}
    pending_program_ids = sorted({project.program_id for project in projects if project.program_id is not None})
    while pending_program_ids:
        program_id = pending_program_ids.pop(0)
        if program_id in programs_by_id:
            continue
        program = (
            db.query(Program)
            .filter(Program.id == program_id, Program.deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not program:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Linked project has an unavailable program")
        programs_by_id[program.id] = program
        if program.parent_id is not None and program.parent_id not in programs_by_id:
            pending_program_ids.append(program.parent_id)
            pending_program_ids.sort()
    return [programs_by_id[program_id] for program_id in sorted(programs_by_id)]


def _get_item(db: Session, object_type: str, object_id: int):
    model = MODEL_BY_TYPE.get(object_type)
    if not model:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported workflow object type")
    item = cached_runtime_value(
        db,
        "items",
        (object_type, object_id),
        lambda: db.query(model).filter(model.id == object_id, getattr(model, "deleted", 0) == 0).first(),
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow object not found")
    return item


def _get_item_for_transition(db: Session, object_type: str, object_id: int):
    model = MODEL_BY_TYPE.get(object_type)
    if not model:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported workflow object type")
    item = (
        db.query(model)
        .filter(model.id == object_id, getattr(model, "deleted", 0) == 0)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow object not found")
    return item


def _get_item_for_execution(
    db: Session,
    object_type: str,
    object_id: int,
    request: WorkflowTransitionExecuteRequest,
):
    if object_type == "iteration":
        return _get_item_for_transition(db, object_type, object_id)

    for attempt in range(TRANSITION_LOCK_RETRY_LIMIT):
        preview = _get_item(db, object_type, object_id)
        iteration_ids = {getattr(preview, "iteration_id", None)}
        target_iteration_id = _transition_target_iteration_id(db, object_type, preview, request)
        iteration_ids.add(target_iteration_id)
        if object_type == "requirement" and target_iteration_id is not None:
            iteration_ids.update(
                iteration_id
                for iteration_id, in db.query(Task.iteration_id).filter(
                    Task.requirement_id == preview.id,
                    Task.deleted == 0,
                ).all()
            )
            iteration_ids.update(
                iteration_id
                for iteration_id, in db.query(TestCase.iteration_id).filter(
                    TestCase.requirement_id == preview.id,
                    TestCase.deleted == 0,
                ).all()
            )
        locked_iterations = (
            lock_iterations_for_mutation(db, iteration_ids)
            if any(iteration_id is not None for iteration_id in iteration_ids)
            else {}
        )
        item = _get_item_for_transition(db, object_type, object_id)
        refreshed_iteration_id = getattr(item, "iteration_id", None)
        if refreshed_iteration_id is None or refreshed_iteration_id in locked_iterations:
            item._transition_locked_iterations = locked_iterations
            item._transition_target_iteration_id = target_iteration_id
            return item

        db.rollback()
        if attempt + 1 < TRANSITION_LOCK_RETRY_LIMIT:
            ensure_default_workflow_templates(db)

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "ITERATION_STATE_CONFLICT",
            "message": "Iteration membership changed during transition; refresh and retry",
        },
    )


def _activation_target_iteration_id(
    db: Session,
    object_type: str,
    item,
    request: WorkflowTransitionExecuteRequest,
) -> int | None:
    if object_type not in {"bug", "requirement"}:
        return None
    target_iteration_id = _request_target_iteration_id(request.payload or {})
    expected_action_key = "activate" if object_type == "bug" else "defer"
    target_transition = db.query(WorkflowTransition.id).filter(
        WorkflowTransition.id == request.transition_id,
        WorkflowTransition.definition_id == item.workflow_definition_id,
        WorkflowTransition.action_key == expected_action_key,
        WorkflowTransition.enabled == True,  # noqa: E712
    ).first()
    if not target_transition:
        return None
    if target_iteration_id is not None:
        return target_iteration_id
    if object_type == "requirement":
        return fallback_iteration_for_project(
            db, item.project_id, exclude_iteration_id=getattr(item, "iteration_id", None)
        ).id
    return None


def _transition_target_iteration_id(
    db: Session,
    object_type: str,
    item,
    request: WorkflowTransitionExecuteRequest,
) -> int | None:
    activation_target_id = _activation_target_iteration_id(db, object_type, item, request)
    if activation_target_id is not None:
        return activation_target_id
    return None


def _request_target_iteration_id(payload: dict[str, Any]) -> int | None:
    value = payload.get("target_iteration_id")
    if value is None:
        value = payload.get("iteration_id")
    return _parse_target_iteration_id(value) if value is not None else None


def _parse_target_iteration_id(value) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_TARGET_ITERATION_ID",
                "message": "target_iteration_id must be a positive integer",
            },
        )
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_TARGET_ITERATION_ID",
                "message": "target_iteration_id must be a number",
            },
        ) from exc
    if parsed <= 0 or (isinstance(value, str) and not value.strip().isdigit()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_TARGET_ITERATION_ID",
                "message": "target_iteration_id must be a positive integer",
            },
        )
    return parsed


def _link_reactivation_history_to_operation(
    db: Session,
    bug_id: int,
    selected_values: dict[str, Any],
    operation_log_id: int,
) -> None:
    source_iteration_id = selected_values.get("source_iteration_id")
    target_iteration_id = selected_values.get("target_iteration_id")
    if not source_iteration_id or not target_iteration_id:
        return
    source_row = (
        db.query(WorkItemIterationHistory)
        .filter(
            WorkItemIterationHistory.object_type == "bug",
            WorkItemIterationHistory.object_id == bug_id,
            WorkItemIterationHistory.iteration_id == source_iteration_id,
            WorkItemIterationHistory.leave_reason == "reactivated",
        )
        .order_by(WorkItemIterationHistory.id.desc())
        .first()
    )
    target_row = (
        db.query(WorkItemIterationHistory)
        .filter(
            WorkItemIterationHistory.object_type == "bug",
            WorkItemIterationHistory.object_id == bug_id,
            WorkItemIterationHistory.iteration_id == target_iteration_id,
            WorkItemIterationHistory.enter_reason == "reactivated",
            WorkItemIterationHistory.left_at.is_(None),
        )
        .order_by(WorkItemIterationHistory.id.desc())
        .first()
    )
    for row in (source_row, target_row):
        if row:
            row.operation_log_id = operation_log_id


def _resolve_definition_context(db: Session, object_type: str, item):
    definition = cached_runtime_value(
        db,
        "definitions",
        (object_type, item.workflow_definition_id),
        lambda: db.query(WorkflowDefinition).filter(
            WorkflowDefinition.id == item.workflow_definition_id,
            WorkflowDefinition.object_type == object_type,
        ).first(),
    )
    state_record = cached_runtime_value(
        db,
        "states",
        (item.workflow_definition_id, item.current_state_id),
        lambda: db.query(WorkflowState).filter(
            WorkflowState.id == item.current_state_id,
            WorkflowState.definition_id == item.workflow_definition_id,
        ).first(),
    )
    if not definition or not state_record:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{object_type} {item.id} has invalid workflow state references",
        )
    return definition, state_record


def _get_executable_transition(db: Session, object_type: str, item, transition_id: int):
    definition, current_state = _resolve_definition_context(db, object_type, item)
    transitions = (
        db.query(WorkflowTransition)
        .filter(
            WorkflowTransition.definition_id == definition.id,
            WorkflowTransition.from_state_id == current_state.id,
            WorkflowTransition.id == transition_id,
            WorkflowTransition.enabled == True,  # noqa: E712
        )
        .order_by(WorkflowTransition.sort_order.asc(), WorkflowTransition.id.asc())
        .all()
    )
    for transition in transitions:
        if _matches_transition_condition(item, transition):
            return transition, current_state
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Workflow transition not available")


def _transition_read(db: Session, item, transition: WorkflowTransition, actor: User | None) -> WorkflowTransitionActionRead:
    ui_config = transition.ui_config or {}
    form_config = dict(transition.form_config or {})
    fields = [dict(field) for field in form_config.get("fields") or []]
    for field in fields:
        if field.get("field") == "bug_type" and field.get("type") == "select":
            field["options"] = bug_type_options(db)
    object_type = _object_type_for_item(item)
    if fields:
        form_config["fields"] = fields
    handler_rule = transition.handler_rule or {}
    condition_config = transition.condition_config or {}
    routes = condition_config.get("routes") or {}
    allowed_target_state_ids = sorted({int(value) for value in routes.values()}) if routes else []
    dictionary_targets = {}
    if condition_config.get("route_dictionary") == "bug_type":
        dictionary_targets = _bug_dictionary_target_state_ids(db, transition.definition_id)
        allowed_target_state_ids = sorted(set(dictionary_targets.values()))
    if object_type == "bug" and transition.action_key in BUG_CLASSIFICATION_ACTIONS:
        form_config["verification_state_ids"] = sorted(_bug_verification_state_ids(db, transition.definition_id))
        for field in fields:
            if field.get("field") == "bug_type" and field.get("type") == "select":
                for option in field.get("options", []):
                    option["target_state_id"] = (
                        dictionary_targets[option["is_real_bug"]] if dictionary_targets
                        else routes.get(option["value"], transition.to_state_id)
                    )
        # Include workflows saved before the note field was introduced.
        if transition.action_key == "confirm_bug_type" and not any(
            field.get("field") in {"remark", "reason"} for field in fields
        ):
            fields.append({
                "field": "remark", "label": "判定说明", "type": "textarea", "rows": 3,
                "required": False, "max_length": BUG_CLASSIFICATION_NOTE_LIMIT,
                "placeholder": "请说明判断依据，方便测试人员复核",
            })
            form_config["fields"] = fields
    allowed_target_states = (
        db.query(WorkflowState)
        .filter(WorkflowState.id.in_(allowed_target_state_ids))
        .order_by(WorkflowState.id.asc())
        .all()
        if allowed_target_state_ids else []
    )
    component_route = resolve_component_transition_route(db, _object_type_for_item(item), item, transition)
    component_allows_manual_owner = bool(component_route and component_route["next_owner_mode"] == "manual")
    if (handler_rule.get("allow_manual_owner") or component_allows_manual_owner) and "allow_manual_owner" not in form_config:
        form_config["allow_manual_owner"] = True
    eligible_assignee_ids = (
        _eligible_transition_assignee_ids(db, item, transition, handler_rule, component_route)
        if handler_rule.get("allow_manual_owner") or component_allows_manual_owner
        else []
    )
    return WorkflowTransitionActionRead(
        transition_id=transition.id,
        action_key=transition.action_key,
        action_name=transition.action_name,
        from_state_id=transition.from_state_id,
        to_state_id=transition.to_state_id,
        button_type=ui_config.get("button_type", "primary"),
        list_display=ui_config.get("list_display", "more"),
        sort_order=transition.sort_order or 100,
        requires_form=bool((form_config.get("fields") or [])),
        confirm_required=bool(ui_config.get("confirm_required", False)),
        routing_mode=condition_config.get("routing_mode"),
        allowed_target_state_ids=allowed_target_state_ids,
        allowed_target_states=[
            {"id": state.id, "status_name": state.status_name}
            for state in allowed_target_states
        ],
        ui_config=ui_config,
        form_config=form_config,
        eligible_assignee_ids=eligible_assignee_ids,
        bulk_assignment=_bulk_assignment_metadata(db, item, transition, actor),
        bulk_claim=_bulk_claim_metadata(db, item, transition, actor),
    )


def _bulk_claim_metadata(
    db: Session,
    item,
    transition: WorkflowTransition,
    actor: User | None,
) -> dict[str, bool]:
    project_id = _project_id_for_item(db, _object_type_for_item(item), item)
    project = (
        cached_runtime_value(
            db,
            "projects",
            project_id,
            lambda: db.query(Project).filter(Project.id == project_id, Project.deleted == 0).first(),
        )
        if project_id else None
    )
    return {
        "supported": bool(
            actor
            and transition.action_key == "claim"
            and project
            and not is_terminal_state(project)
        )
    }


def _transition_enters_execution(db: Session, transition: WorkflowTransition) -> bool:
    target_state_ids = {transition.to_state_id}
    target_state_ids.update(
        int(state_id)
        for state_id in ((transition.condition_config or {}).get("routes") or {}).values()
    )
    return bool(
        db.query(WorkflowState.id)
        .filter(
            WorkflowState.id.in_(target_state_ids),
            WorkflowState.category.in_(("normal", "terminal")),
        )
        .first()
    )


def _delivery_iteration_options(db: Session, project_id: int) -> list[dict[str, Any]]:
    options = []
    iterations = (
        db.query(Iteration)
        .filter(
            Iteration.deleted == 0,
        )
        .order_by(Iteration.id.desc())
        .all()
    )
    for iteration in iterations:
        if is_terminal_state(iteration):
            continue
        if project_id not in iteration_scoped_project_ids(db, iteration.id):
            continue
        options.append({"label": iteration.name, "value": iteration.id})
    return options


def _bulk_assignment_metadata(
    db: Session,
    item,
    transition: WorkflowTransition,
    actor: User | None,
) -> dict[str, Any]:
    handler_rule = transition.handler_rule or {}
    form_fields = (transition.form_config or {}).get("fields") or []
    unsupported_form_fields = [
        field for field in form_fields
        if field.get("field") != "reason" or field.get("required")
    ]
    routing_mode = (transition.condition_config or {}).get("routing_mode")
    project_id = _project_id_for_item(db, _object_type_for_item(item), item)
    project = (
        cached_runtime_value(
            db,
            "projects",
            project_id,
            lambda: db.query(Project).filter(Project.id == project_id, Project.deleted == 0).first(),
        )
        if project_id else None
    )
    component_route = resolve_component_transition_route(db, _object_type_for_item(item), item, transition)
    allows_manual_owner = handler_rule.get("allow_manual_owner") or bool(
        component_route and component_route["next_owner_mode"] == "manual"
    )
    supported = bool(
        project
        and not is_terminal_state(project)
        and allows_manual_owner
        and not unsupported_form_fields
        and routing_mode not in {"manual_allowed", "automatic_with_override"}
    )
    if not supported:
        return {
            "supported": False,
            "requires_delegate_reason": False,
            "eligible_assignee_ids": [],
        }
    return {
        "supported": True,
        "requires_delegate_reason": _is_delegated(db, item, actor, transition=transition),
        "eligible_assignee_ids": _eligible_transition_assignee_ids(db, item, transition, handler_rule, component_route),
    }


def _transition_role_ids(db: Session, transition_id: int | None, purpose: str) -> list[int]:
    if not transition_id:
        return []
    return cached_runtime_value(
        db,
        "transition_role_ids",
        (transition_id, purpose),
        lambda: [
            role_id
            for (role_id,) in db.query(WorkflowTransitionRole.role_id)
            .filter(WorkflowTransitionRole.transition_id == transition_id, WorkflowTransitionRole.purpose == purpose)
            .order_by(WorkflowTransitionRole.sort_order.asc(), WorkflowTransitionRole.id.asc())
            .all()
        ],
    )


def _eligible_manual_assignee_ids(db: Session, project_id: int | None, rule: dict[str, Any]) -> list[int]:
    if not project_id:
        return []
    role_ids = _transition_role_ids(db, rule.get("_transition_id"), "target")
    query = (
        db.query(ProjectMember.user_id)
        .join(User, User.id == ProjectMember.user_id)
        .filter(
            ProjectMember.project_id == project_id,
            User.deleted == 0,
            User.is_active.is_(True),
        )
    )
    if role_ids:
        query = query.filter(ProjectMember.role_id.in_(role_ids))
    return sorted({row.user_id for row in query.all()})


def _eligible_transition_assignee_ids(
    db: Session,
    item,
    transition: WorkflowTransition,
    rule: dict[str, Any],
    component_route: dict | None = None,
) -> list[int]:
    component_route = component_route or resolve_component_transition_route(
        db, _object_type_for_item(item), item, transition
    )
    if component_route is not None:
        return component_route["eligible_manual_owner_ids"]
    component_members = active_primary_component_members(db, _object_type_for_item(item), item)
    if component_members is not None:
        role_ids = _transition_role_ids(db, transition.id, "target")
        if not role_ids:
            return sorted({member.user_id for member in component_members})
        return sorted({member.user_id for member in component_members if member.role_id in role_ids})
    return _eligible_manual_assignee_ids(
        db,
        project_id=_project_id_for_item(db, _object_type_for_item(item), item),
        rule={**rule, "_transition_id": transition.id},
    )


def _matches_transition_condition(item, transition: WorkflowTransition) -> bool:
    condition_config = transition.condition_config or {}
    task_types = condition_config.get("task_types")
    if task_types and getattr(item, "task_type", None) not in task_types:
        return False
    return True


def _bug_iteration_is_active(db: Session, bug: Bug) -> bool:
    return _item_iteration_is_active(db, bug)


def _item_iteration_is_active(db: Session, item) -> bool:
    iteration_id = getattr(item, "iteration_id", None)
    if iteration_id is None:
        return False
    iteration = (
        db.query(Iteration)
        .filter(Iteration.id == iteration_id, Iteration.deleted == 0)
        .first()
    )
    return bool(iteration and is_iteration_active(db, iteration))


def _can_see_transition(db: Session, object_type: str, item, transition: WorkflowTransition, actor: User | None) -> bool:
    if transition.ui_config and transition.ui_config.get("hidden") is True:
        return False
    if not _matches_ownerless_visibility(object_type, item, transition):
        return False
    component_route = resolve_component_transition_route(db, object_type, item, transition)
    if component_route is not None:
        if not actor:
            return False
        if not is_system_admin(db, actor.id) and actor.id not in component_route["eligible_executor_ids"]:
            return False
    if not _handler_allowed(db, object_type, item, transition, actor):
        return False
    return _role_allowed(db, object_type, item, transition, actor)


def owner_has_executable_current_action(db: Session, object_type: str, item, owner: User) -> bool:
    """Return whether an assigned owner can execute at least one current human action."""
    human_transitions = current_core_transitions(db, item)
    if not human_transitions:
        return True
    return any(_can_see_transition(db, object_type, item, transition, owner) for transition in human_transitions)


def current_core_transitions(db: Session, item) -> list[WorkflowTransition]:
    transitions = db.query(WorkflowTransition).filter(
        WorkflowTransition.definition_id == item.workflow_definition_id,
        WorkflowTransition.from_state_id == item.current_state_id,
        WorkflowTransition.enabled.is_(True),
    ).all()
    return [
        transition for transition in transitions
        if not (transition.ui_config or {}).get("hidden")
        and not _is_system_action(transition)
        and (transition.ui_config or {}).get("action_category", "process") == "process"
        and _matches_transition_condition(item, transition)
    ]


def _ensure_can_execute(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    actor: User | None,
    request: WorkflowTransitionExecuteRequest,
    *,
    allow_system_action: bool = False,
    inherit_parent_permission: bool = False,
) -> None:
    if (
        object_type == "bug"
        and not _bug_iteration_is_active(db, item)
        and not _is_allowed_inactive_bug_transition(
            db.query(WorkflowState).filter(WorkflowState.id == item.current_state_id).first(),
            transition,
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "BUG_ITERATION_NOT_ACTIVE",
                "message": "Bug 所属迭代未进行中，无法执行工作流流转",
            },
        )
    if _is_system_action(transition) and not allow_system_action:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="System workflow transition cannot be executed manually")
    delegated = object_type != "project" and _is_delegated(db, item, actor, transition=transition)
    if not _matches_ownerless_visibility(object_type, item, transition):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Workflow transition not available for current handler state")
    if not inherit_parent_permission and not _handler_allowed(db, object_type, item, transition, actor):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only current handler can execute transition")
    if delegated and not request.delegate_reason:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Delegate reason is required")
    if not inherit_parent_permission and not _role_allowed(db, object_type, item, transition, actor):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Transition role not allowed")
    if (transition.handler_rule or {}).get("target_type") == "explicit_owner" and not request.next_owner_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Next handler is required")


def _is_allowed_inactive_bug_transition(
    current_state: WorkflowState | None,
    transition: WorkflowTransition,
) -> bool:
    if transition.action_key in {"activate", "claim", "assign", "unassign"}:
        return True
    if current_state is None:
        return False
    if current_state.state_role == "unassigned":
        return transition.action_key == "edit"
    if current_state.state_role == "waiting_iteration":
        return transition.action_key in {"transfer", "change_handler", "edit"}
    return False

def _handler_allowed(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    actor: User | None,
) -> bool:
    if object_type == "iteration":
        return can_manage_iteration(db, item.id, actor)
    if object_type == "project":
        return can_govern_project(db, item.id, actor)
    scope = (transition.ui_config or {}).get("handler_scope")
    if not actor:
        return object_type in {"iteration", "project"}
    component_roles = active_primary_component_member_roles(db, object_type, item, actor.id)
    if component_roles is not None and not component_roles and not is_system_admin(db, actor.id):
        return False
    project_id = _project_id_for_item(db, object_type, item)
    if scope == "allowed_identity":
        return True
    if scope == "project_member":
        return is_project_member(db, project_id, actor.id)
    owner_id = getattr(item, "owner_id", None)
    if scope == "current_handler":
        return owner_id == actor.id
    if owner_id:
        return owner_id == actor.id or _is_delegated(db, item, actor)
    if object_type in {"iteration", "project"}:
        return True
    return is_project_member(db, project_id, actor.id) or can_admin_action(db, project_id, actor.id)


def _matches_ownerless_visibility(object_type: str, item, transition: WorkflowTransition) -> bool:
    if object_type not in {"requirement", "task", "bug"}:
        return True
    ui_config = transition.ui_config or {}
    owner_id = getattr(item, "owner_id", None)
    if ui_config.get("ownerless_only") is True:
        return owner_id is None
    if ui_config.get("requires_owner") is True and ui_config.get("handler_scope") == "current_handler":
        return owner_id is not None
    return True


def _role_allowed(db: Session, object_type: str, item, transition: WorkflowTransition, actor: User | None) -> bool:
    if object_type == "iteration":
        return can_manage_iteration(db, item.id, actor)
    if not actor:
        return False
    project_id = _project_id_for_item(db, object_type, item)
    if not project_id:
        return True
    if is_system_admin(db, actor.id):
        return True
    business_role_ids = set(_transition_role_ids(db, transition.id, "allowed"))
    if business_role_ids & project_member_role_ids(db, project_id, actor.id):
        return True
    allowed_identities = _split_csv(transition.allowed_roles)
    if not allowed_identities:
        return bool(business_role_ids) is False
    identities = _actor_identities(db, object_type, item, actor)
    return bool(set(allowed_identities) & identities)


def _actor_identities(db: Session, object_type: str, item, actor: User | None) -> set[str]:
    if not actor:
        return set()
    project_id = _project_id_for_item(db, object_type, item)
    identities: set[str] = set()
    if is_system_admin(db, actor.id):
        identities.add("system_admin")
    if is_project_owner(db, project_id, actor.id):
        identities.add("project_owner")
    if is_project_member(db, project_id, actor.id):
        identities.add("project_member")
    if getattr(item, "owner_id", None) == actor.id:
        identities.update({"current_handler", "owner"})
    if getattr(item, "creator_id", None) == actor.id:
        identities.add("creator")
    if object_type == "bug" and _is_bug_tester(db, item, actor.id):
        identities.add("tester")
    return identities


def _is_bug_tester(db: Session, bug: Bug, actor_id: int) -> bool:
    if getattr(bug, "verified_by", None) == actor_id:
        return True
    if bug.test_case_id:
        test_case = db.query(TestCase).filter(TestCase.id == bug.test_case_id, TestCase.deleted == 0).first()
        if test_case and test_case.default_tester_id == actor_id:
            return True
    if bug.test_run_id:
        test_run = db.query(TestRun).filter(TestRun.id == bug.test_run_id, TestRun.deleted == 0).first()
        if test_run and test_run.test_owner_id == actor_id:
            return True
    return False


def _is_delegated(
    db: Session, item, actor: User | None, *, transition: WorkflowTransition | None = None,
) -> bool:
    if not actor:
        return False
    # These scopes authorize actors directly; management status does not turn
    # their own permitted workflow action into acting on another user's behalf.
    if transition and (transition.ui_config or {}).get("handler_scope") in {"allowed_identity", "project_member"}:
        return False
    owner_id = getattr(item, "owner_id", None)
    if owner_id is None:
        return False
    if owner_id == actor.id:
        return False
    if _object_type_for_item(item) == "iteration":
        return can_manage_iteration(db, item.id, actor)
    project_id = _project_id_for_item(db, _object_type_for_item(item), item)
    return can_admin_action(db, project_id, actor.id)


def _selected_values(request: WorkflowTransitionExecuteRequest) -> dict[str, Any]:
    if request.selected_values:
        return dict(request.selected_values)
    return dict(request.payload.get("selected_values") or {})


def _resolve_target_states(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    selected_values: dict[str, Any],
) -> tuple[WorkflowState, WorkflowState]:
    default_target_state_id = transition.to_state_id
    resolved_target_state_id = transition.to_state_id
    condition_config = transition.condition_config or {}

    owner_targets = condition_config.get("target_state_id_by_owner") or {}
    if owner_targets:
        target_owner_id = request.next_owner_id if request.next_owner_id is not None else getattr(item, "owner_id", None)
        default_target_state_id = owner_targets.get(
            "with_owner" if target_owner_id else "without_owner",
            transition.to_state_id,
        )
        resolved_target_state_id = default_target_state_id

    iteration_phase_targets = condition_config.get("target_state_role_by_iteration_phase") or {}
    if iteration_phase_targets:
        phase = "active" if _item_iteration_is_active(db, item) else "inactive"
        state_role = iteration_phase_targets.get(phase)
        if state_role is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Workflow iteration-phase route is incomplete")
        state = state_for_role(db, transition.definition_id, str(state_role))
        default_target_state_id = state.id
        resolved_target_state_id = state.id

    routes = condition_config.get("routes") or {}
    route_dictionary = condition_config.get("route_dictionary")
    allowed_target_state_ids = {int(value) for value in routes.values()} if routes else set()
    if routes or route_dictionary:
        field_name = condition_config.get("field")
        selected_value = selected_values.get(field_name) if field_name else None
        if selected_value is None and field_name:
            selected_value = request.payload.get(field_name)
            if selected_value is not None:
                selected_values[field_name] = selected_value
        if field_name and selected_value is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field_name} is required")

        if route_dictionary == "bug_type":
            dictionary_item = get_enabled_bug_type(db, str(selected_value))
            dictionary_targets = _bug_dictionary_target_state_ids(db, transition.definition_id)
            default_target_state_id = dictionary_targets[dictionary_item.is_real_bug]
            allowed_target_state_ids = set(dictionary_targets.values())
            selected_values["bug_type_name"] = dictionary_item.display_name
            selected_values["is_real_bug"] = dictionary_item.is_real_bug
            selected_values["dictionary_default_target_state_id"] = default_target_state_id
        else:
            default_target_state_id = routes.get(selected_value)
        if default_target_state_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Workflow routing configuration missing for selected value")
        resolved_target_state_id = default_target_state_id

        selected_target_state_id = request.selected_target_state_id or request.payload.get("selected_target_state_id")
        routing_mode = condition_config.get("routing_mode", "automatic")
        if routing_mode == "automatic" and selected_target_state_id is not None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Automatic routing does not allow a selected target state")
        if routing_mode == "manual_allowed" and selected_target_state_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Selected target state is required")
        if selected_target_state_id is not None:
            selected_target_state_id = int(selected_target_state_id)
            if selected_target_state_id not in allowed_target_state_ids:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Selected target state is not allowed")
            if routing_mode == "automatic_with_override" and selected_target_state_id != default_target_state_id:
                override_role_ids = set(condition_config.get("allow_override_role_ids") or [])
                project_id = _project_id_for_item(db, object_type, item)
                can_override = bool(
                    actor
                    and is_system_admin(db, actor.id)
                    or actor and db.query(ProjectMember.id).filter(
                        ProjectMember.project_id == project_id,
                        ProjectMember.user_id == actor.id,
                        ProjectMember.role_id.in_(override_role_ids),
                    ).first()
                )
                if not can_override:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Target state override is not allowed")
                override_reason = request.override_reason or request.payload.get("override_reason")
                if not (override_reason or "").strip():
                    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Target state override reason is required")
            resolved_target_state_id = selected_target_state_id

    return (
        _state_for_id(db, transition.definition_id, int(default_target_state_id)),
        _state_for_id(db, transition.definition_id, int(resolved_target_state_id)),
    )


def _state_for_id(db: Session, definition_id: int, state_id: int) -> WorkflowState:
    state_record = db.query(WorkflowState).filter(
        WorkflowState.id == state_id,
        WorkflowState.definition_id == definition_id,
    ).first()
    if not state_record:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Workflow target state is missing for definition {definition_id}: {state_id}",
        )
    return state_record


def _classification_note(payload: dict, action: str, direct: bool) -> str | None:
    # Store the human explanation separately from automatic handler changes in the log.
    for key in ("remark", "reason"):
        value = payload.get(key)
        if value is not None:
            if not isinstance(value, str) or len(value.strip()) > BUG_CLASSIFICATION_NOTE_LIMIT:
                raise HTTPException(status_code=422, detail=f"判定说明须为不超过 {BUG_CLASSIFICATION_NOTE_LIMIT} 字的文本")
            payload[key] = value.strip() or None
    reason = payload.get("reason")
    if action == "reclassify_bug_type" and not reason:
        raise HTTPException(status_code=422, detail="Reclassification reason is required")
    note = reason if action == "reclassify_bug_type" else payload.get("remark") or reason
    if direct and not note:
        raise HTTPException(status_code=422, detail="直接进入验证时，请填写跳过代码评审的判定说明")
    # The existing reason column is limited to 64 characters. Keep longer explanations intact.
    if reason and len(reason) > 64:
        payload["remark"] = _append_remark(payload.get("remark"), reason)
        payload["reason"] = None
    return note


def _bug_verification_state_ids(db: Session, definition_id: int) -> set[int]:
    def load_ids():
        return {
            state_id for (state_id,) in db.query(WorkflowState.id).join(
                WorkflowTransition, WorkflowTransition.from_state_id == WorkflowState.id,
            ).filter(
                WorkflowState.definition_id == definition_id,
                WorkflowState.enabled.is_(True),
                WorkflowTransition.definition_id == definition_id,
                WorkflowTransition.action_key == "verification_passed",
                WorkflowTransition.enabled.is_(True),
            )
        }

    return cached_runtime_value(db, "bug_verification_states", definition_id, load_ids)


def _bug_dictionary_target_state_ids(db: Session, definition_id: int) -> dict[bool | None, int]:
    def load_targets():
        # Repair is a state role; submission may be disabled or moved behind Code Review.
        repair = state_for_role(db, definition_id, "active_work")
        verification_ids = _bug_verification_state_ids(db, definition_id)
        if len(verification_ids) != 1 or repair.id in verification_ids:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "BUG_DICTIONARY_ROUTING_INVALID",
                    "message": "缺陷类型路由必须配置唯一且启用的待验证状态，并与修复状态区分",
                    "definition_id": definition_id,
                },
            )
        verification_id = next(iter(verification_ids))
        # Environment/requirement issues deliberately have an undecided
        # classification. Like non-bugs, they go to verification, not repair.
        return {True: repair.id, False: verification_id, None: verification_id}

    return cached_runtime_value(db, "bug_dictionary_targets", definition_id, load_targets)


def _apply_domain_payload(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    selected_values: dict[str, Any],
) -> None:
    payload = request.payload or {}
    if object_type == "requirement" and transition.action_key == "defer":
        _defer_requirement_links(db, item, payload, actor)
    if object_type == "bug" and transition.action_key in BUG_CLASSIFICATION_ACTIONS:
        bug_type = selected_values.get("bug_type")
        if not bug_type:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="bug_type is required")
        dictionary_item = get_enabled_bug_type(db, str(bug_type))
        selected_values["bug_type_name"] = dictionary_item.display_name
        selected_values["is_real_bug"] = dictionary_item.is_real_bug
        item.bug_type = bug_type
    if object_type == "bug" and transition.action_key == "submit_verification":
        item.resolve_time = _parse_effective_time(payload) or datetime.now()
        item.resolved_by = actor.id if actor else None
    if object_type == "bug" and transition.action_key == "verification_passed":
        item.verify_result = payload.get("verify_result") or "passed"
        item.verify_time = _parse_effective_time(payload) or datetime.now()
        item.verified_by = actor.id if actor else None
        item.close_reason = payload.get("reason") or "verified"
    if object_type == "bug" and transition.action_key == "verification_failed":
        item.verify_result = payload.get("verify_result") or "failed"
        item.verify_time = _parse_effective_time(payload) or datetime.now()
        item.verified_by = actor.id if actor else None
    if object_type == "bug" and transition.action_key in {"verification_failed", "return_reopen"}:
        item.reopen_count = (item.reopen_count or 0) + 1
    if object_type == "bug" and transition.action_key == "activate":
        _apply_bug_activation(db, item, request, actor, selected_values)
    if object_type == "iteration":
        effective_time = _parse_effective_time(payload) or datetime.now()
        if transition.action_key == "start":
            item.actual_start_date = effective_time.date()
        elif transition.action_key in {"complete", "cancel"}:
            item.actual_end_date = effective_time.date()
    if object_type == "project":
        effective_time = _parse_effective_time(payload)
        if transition.action_key == "start":
            if not effective_time:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="effective_time is required")
            item.actual_start_date = effective_time.date()
        elif transition.action_key == "close":
            if not effective_time:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="effective_time is required")
            item.actual_end_date = effective_time.date()
        elif transition.action_key == "activate":
            item.actual_end_date = None


def _apply_bug_activation(
    db: Session,
    bug: Bug,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    selected_values: dict[str, Any],
) -> None:
    payload = request.payload or {}
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "REOPEN_REASON_REQUIRED", "message": "重新激活原因不能为空"},
        )

    parsed_target_iteration_id = _request_target_iteration_id(payload)
    maintenance_component_id = _parse_maintenance_component_id(payload.get("maintenance_component_id"))
    locked_iterations = getattr(bug, "_transition_locked_iterations", {})
    required_iteration_ids = {
        iteration_id
        for iteration_id in (bug.iteration_id, parsed_target_iteration_id)
        if iteration_id is not None
    }
    if not required_iteration_ids.issubset(locked_iterations):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ITERATION_STATE_CONFLICT",
                "message": "Iteration membership changed during transition; refresh and retry",
            },
        )
    source_iteration = locked_iterations.get(bug.iteration_id)
    source_is_active = bool(
        source_iteration
        and is_iteration_active(db, source_iteration)
    )
    if not source_is_active and parsed_target_iteration_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TARGET_ITERATION_REQUIRED", "message": "请选择进行中的目标迭代"},
        )

    target_iteration = source_iteration
    maintenance_component = None
    if maintenance_component_id:
        maintenance_component = (
            db.query(BusinessComponent)
            .filter(BusinessComponent.id == maintenance_component_id, BusinessComponent.enabled.is_(True))
            .with_for_update()
            .first()
        )
        if not maintenance_component or maintenance_component.source_project_id != bug.project_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "INVALID_MAINTENANCE_COMPONENT", "message": "维护组件未承接当前 Bug 所属项目"})
        if not parsed_target_iteration_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "TARGET_ITERATION_REQUIRED", "message": "请选择维护项目的进行中迭代"})
    if parsed_target_iteration_id:
        target_iteration = locked_iterations.get(parsed_target_iteration_id)
        if not target_iteration:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "TARGET_ITERATION_NOT_ACTIVE", "message": "目标迭代必须处于进行中"},
            )
        ensure_delivery_iteration(target_iteration)
        if not is_iteration_active(db, target_iteration):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "TARGET_ITERATION_NOT_ACTIVE", "message": "目标迭代必须处于进行中"},
            )
        target_project_id = maintenance_component.project_id if maintenance_component else bug.project_id
        if target_project_id not in iteration_scoped_project_ids(db, target_iteration.id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "TARGET_ITERATION_OUT_OF_SCOPE", "message": "目标迭代不覆盖 Bug 所属项目"},
            )

    target_project_id = maintenance_component.project_id if maintenance_component else bug.project_id
    if not can_view_project_work_items(db, target_project_id, actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "PROJECT_ACCESS_DENIED", "message": "No access to target iteration project"},
        )

    original_owner_id = bug.owner_id
    maintenance_context = None
    if maintenance_component:
        target_workflow_values = initial_workflow_values(
            db,
            "bug",
            maintenance_component.project_id,
            maintenance_component.id,
        )
        old_project_id = bug.project_id
        old_definition_id = bug.workflow_definition_id
        old_state_id = bug.current_state_id
        maintenance_context = {
            "component_id": maintenance_component.id,
            "source_project_id": old_project_id,
            "target_project_id": maintenance_component.project_id,
            "old_definition_id": old_definition_id,
            "old_state_id": old_state_id,
            "workflow_values": target_workflow_values,
        }

    if target_iteration and target_iteration.id != bug.iteration_id:
        move_work_item_to_iteration(
            db,
            bug,
            target_iteration.id,
            actor_id=actor.id if actor else None,
            reason="reactivated",
            record_same_iteration_transition=True,
        )
    elif target_iteration:
        move_work_item_to_iteration(
            db,
            bug,
            target_iteration.id,
            actor_id=actor.id if actor else None,
            reason="reactivated",
            record_same_iteration_transition=True,
        )

    if maintenance_context:
        bug.project_id = maintenance_context["target_project_id"]
        replace_work_item_components(db, "bug", bug.id, bug.project_id, maintenance_context["component_id"], [])
        bug._maintenance_activation_context = maintenance_context

    before_count = bug.reopen_count or 0
    bug.reopen_count = before_count + 1
    selected_values.update(
        {
            "reopen_reason": reason,
            "source_iteration_id": source_iteration.id if source_iteration else None,
            "target_iteration_id": target_iteration.id if target_iteration else None,
            "original_owner_id": original_owner_id,
            "reopen_count_before": before_count,
            "reopen_count_after": bug.reopen_count,
        }
    )


def _parse_maintenance_component_id(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "INVALID_MAINTENANCE_COMPONENT", "message": "维护组件无效"}) from exc
    if parsed <= 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "INVALID_MAINTENANCE_COMPONENT", "message": "维护组件无效"})
    return parsed


def _apply_maintenance_component_workflow(
    db: Session,
    bug: Bug,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    selected_values: dict[str, Any],
) -> None:
    context = getattr(bug, "_maintenance_activation_context", None)
    if not context:
        return
    workflow_values = context["workflow_values"]
    bug.workflow_definition_id = workflow_values["workflow_definition_id"]
    bug.current_state_id = workflow_values["current_state_id"]
    db.add(WorkflowMigrationLog(
        object_type="bug", object_id=bug.id,
        old_definition_id=context["old_definition_id"], old_state_id=context["old_state_id"],
        new_definition_id=bug.workflow_definition_id, new_state_id=bug.current_state_id,
        reason=str((request.payload or {}).get("reason") or "重新激活迁移至维护组件").strip(),
        actor_id=actor.id if actor else None,
    ))
    selected_values.update({
        "maintenance_component_id": context["component_id"],
        "source_project_id": context["source_project_id"],
        "target_project_id": context["target_project_id"],
    })


def _reactivation_handler_eligibility(
    db: Session,
    bug: Bug,
    user_id: int | None,
    target_state_id: int | None = None,
) -> tuple[bool, dict[str, str] | None]:
    if not user_id:
        return False, None
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return False, {"code": "OWNER_NOT_FOUND", "message": "原处理人账号不存在"}
    if user.deleted:
        return False, {"code": "OWNER_DELETED", "message": "原处理人账号已删除"}
    if not user.is_active:
        return False, {"code": "OWNER_INACTIVE", "message": "原处理人账号已停用"}
    if not bug.project_id:
        return False, {"code": "PROJECT_NOT_CONFIGURED", "message": "Bug 未关联有效项目"}
    if not db.query(ProjectMember.id).filter(
        ProjectMember.project_id == bug.project_id,
        ProjectMember.user_id == user_id,
    ).first():
        return False, {"code": "OWNER_NOT_PROJECT_MEMBER", "message": "原处理人已离开当前项目"}
    original_state_id = bug.current_state_id
    original_owner_id = bug.owner_id
    original_definition_id = bug.workflow_definition_id
    original_state = bug.current_state
    # Candidate checks are previews, including on GET. Never flush their
    # temporary owner/state into the persisted work item.
    with db.no_autoflush:
        try:
            if target_state_id is not None:
                target_state = db.get(WorkflowState, target_state_id)
                bug.current_state_id = target_state_id
                bug.current_state = target_state
                bug.workflow_definition_id = target_state.definition_id
            bug.owner_id = user_id
            if not owner_has_executable_current_action(db, "bug", bug, user):
                return False, {
                    "code": "OWNER_ROLE_NOT_ELIGIBLE",
                    "message": "原处理人角色不符合目标状态处理要求",
                }
            return True, None
        finally:
            bug.current_state = original_state
            bug.current_state_id = original_state_id
            bug.workflow_definition_id = original_definition_id
            bug.owner_id = original_owner_id


def _reactivation_handler_is_eligible(db: Session, bug: Bug, user_id: int | None, target_state_id: int | None = None) -> bool:
    eligible, _ = _reactivation_handler_eligibility(db, bug, user_id, target_state_id)
    return eligible


def _transition_allows_unassigned(transition: WorkflowTransition) -> bool:
    handler_rule = transition.handler_rule or {}
    if "allow_unassigned" in handler_rule:
        return handler_rule.get("allow_unassigned") is True
    return (transition.form_config or {}).get("allow_unassigned") is True


def _ensure_reactivation_handler_eligible(db: Session, bug: Bug, user_id: int) -> None:
    if not _reactivation_handler_is_eligible(db, bug, user_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "HANDLER_NOT_ELIGIBLE", "message": "所选处理人无效或不具备项目处理资格"},
        )


def _bug_activation_transition_read(
    db: Session,
    bug: Bug,
    transition: WorkflowTransition,
    transition_read: WorkflowTransitionActionRead,
) -> WorkflowTransitionActionRead:
    source_iteration = (
        db.query(Iteration).filter(Iteration.id == bug.iteration_id, Iteration.deleted == 0).first()
        if bug.iteration_id
        else None
    )
    source_is_active = bool(
        source_iteration
        and is_iteration_active(db, source_iteration)
    )
    options = []
    maintenance_components = (
        db.query(BusinessComponent, Project)
        .join(Project, Project.id == BusinessComponent.project_id)
        .filter(
            BusinessComponent.source_project_id == bug.project_id,
            BusinessComponent.enabled.is_(True),
            Project.deleted == 0,
        )
        .order_by(Project.id.asc(), BusinessComponent.id.asc())
        .all()
    )
    for iteration in (
        db.query(Iteration)
        .filter(Iteration.deleted == 0)
        .order_by(Iteration.id.desc())
        .all()
    ):
        if not is_iteration_active(db, iteration):
            continue
        if bug.project_id not in iteration_scoped_project_ids(db, iteration.id):
            continue
        options.append({"label": iteration.name, "value": iteration.id})

    default_iteration_id = next((option["value"] for option in options if option["value"] == bug.iteration_id), None)
    form_config = dict(transition_read.form_config or {})
    fields = [dict(field) for field in form_config.get("fields") or []]
    fields = [field for field in fields if field.get("field") != "target_iteration_id"]
    repair_state = state_for_role(db, bug.workflow_definition_id, "active_work")
    unassigned_state = state_for_role(db, bug.workflow_definition_id, "unassigned")
    candidate_ids = [
        user_id for (user_id,) in db.query(ProjectMember.user_id).filter(
            ProjectMember.project_id == bug.project_id,
        ).distinct().order_by(ProjectMember.user_id.asc()).all()
        if _reactivation_handler_is_eligible(db, bug, user_id, repair_state.id)
    ]
    component_route = resolve_component_transition_route(db, "bug", bug, transition)
    if component_route and component_route["next_owner_mode"] == "manual":
        candidate_ids = [user_id for user_id in candidate_ids if user_id in component_route["eligible_manual_owner_ids"]]
    owner_eligible, unavailable_reason = _reactivation_handler_eligibility(db, bug, bug.owner_id, repair_state.id)
    if owner_eligible and bug.owner_id not in candidate_ids:
        owner_eligible = False
        unavailable_reason = {"code": "OWNER_ROLE_NOT_ELIGIBLE", "message": "原处理人角色不符合目标状态处理要求"}
    recommended_owner_id = bug.owner_id if owner_eligible else None
    target_state = repair_state if recommended_owner_id is not None else unassigned_state
    fields[0:0] = [
        {"field": "source_iteration", "label": "原迭代", "type": "text", "readonly": True,
         "default_value": source_iteration.name if source_iteration else "未关联迭代"},
        {"field": "reopen_count", "label": "当前复现次数", "type": "number", "readonly": True,
         "default_value": bug.reopen_count or 0},
        {"field": "target_status", "label": "目标状态", "type": "text", "readonly": True,
         "default_value": target_state.status_name if target_state else None},
        {
            "field": "maintenance_component_id",
            "label": "维护项目 / 组件",
            "type": "select",
            "required": False,
            "options": [
                {"label": f"{project.name} / {component.name}", "value": component.id}
                for component, project in maintenance_components
            ],
        },
        {
            "field": "target_iteration_id",
            "label": "目标进行中迭代",
            "type": "select",
            "required": not source_is_active,
            "options": options,
            "default_value": default_iteration_id,
        },
    ]
    form_config["fields"] = fields
    form_config["allow_manual_owner"] = True
    allow_unassigned = _transition_allows_unassigned(transition)
    form_config["allow_unassigned"] = allow_unassigned
    ui_config = dict(transition_read.ui_config or {})
    ui_config.update(
        {
            "allow_unassigned": allow_unassigned,
            "recommended_owner_id": recommended_owner_id,
            "resolved_default_owner_id": recommended_owner_id,
            "original_owner_id": bug.owner_id,
            "original_owner_eligible": owner_eligible,
            "original_owner_unavailable_reason": unavailable_reason,
            "activation_target_statuses": {
                "with_owner": repair_state.status_name,
                "without_owner": unassigned_state.status_name,
            },
        }
    )
    return transition_read.model_copy(
        update={
            "requires_form": True,
            "form_config": form_config,
            "ui_config": ui_config,
            "eligible_assignee_ids": candidate_ids,
        }
    )


def _run_transition_validator(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    resolved_target_state: WorkflowState | None,
) -> None:
    validators = transition.validator_config if isinstance(transition.validator_config, list) else [transition.validator_config]
    for validator in validators:
        if validator:
            _run_single_transition_validator(db, object_type, item, validator, resolved_target_state)


def _run_single_transition_validator(
    db: Session,
    object_type: str,
    item,
    validator: dict[str, Any],
    resolved_target_state: WorkflowState | None,
) -> None:
    validator_type = validator.get("type")
    if not validator_type:
        return
    if validator_type == "bug_close_gate":
        _require_bug_close_tasks_complete(db, item, validator)
    elif validator_type == "requirement_terminal_gate":
        _require_requirement_relations_complete(db, item, resolved_target_state)
    elif validator_type == "task_descendants_terminal_gate":
        _require_task_descendants_terminal(db, item, resolved_target_state)
    elif validator_type == "iteration_terminal_gate":
        ensure_iteration_items_complete(db, item.id)
    elif validator_type == "project_close_gate":
        _require_project_items_complete(db, item.id)


def _ensure_supported_runtime_configuration(transition: WorkflowTransition) -> None:
    validators = transition.validator_config if isinstance(transition.validator_config, list) else [transition.validator_config]
    for validator in validators:
        if validator and (not isinstance(validator, dict) or validator.get("type") not in SUPPORTED_VALIDATOR_TYPES):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unsupported workflow validator configuration")
    for label, config in (("trigger", transition.trigger_config), ("post action", transition.post_action_config)):
        entries = config if isinstance(config, list) else [config]
        for entry in entries:
            if entry and (not isinstance(entry, dict) or entry.get("type") not in SUPPORTED_AUTOMATION_TYPES):
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unsupported workflow {label} configuration")


def _run_transition_automations(
    db: Session,
    config: dict | list | None,
    stage: str,
    object_type: str,
    item,
    actor: User | None,
    next_owner_id: int | None,
    transition: WorkflowTransition,
) -> list[dict]:
    entries = config if isinstance(config, list) else [config]
    results: list[dict] = []
    for entry in entries:
        if not entry:
            continue
        if entry.get("type") == "system_action":
            continue
        receiver_id = _automation_receiver_id(
            db,
            entry.get("receiver"),
            object_type,
            item,
            actor,
            next_owner_id,
        )
        result = {
            "stage": stage,
            "type": entry["type"],
            "receiver": entry.get("receiver"),
            "receiver_id": receiver_id,
        }
        if receiver_id is None:
            result["status"] = "skipped_no_receiver"
            results.append(result)
            continue
        notification = Notification(
            receiver_id=receiver_id,
            title=str(entry["title"]),
            content=entry.get("content"),
            object_type=object_type,
            object_id=item.id,
            category="workflow",
            source_type="workflow_transition",
            source_id=transition.id,
            metadata_json={"stage": stage, "action_key": transition.action_key},
            is_read=False,
        )
        db.add(notification)
        db.flush()
        result.update({"status": "created", "notification_id": notification.id})
        results.append(result)
    return results


def _is_system_action(transition: WorkflowTransition) -> bool:
    config = transition.trigger_config
    entries = config if isinstance(config, list) else [config]
    return any(isinstance(entry, dict) and entry.get("type") == "system_action" for entry in entries)


def _automation_receiver_id(
    db: Session,
    receiver: str | None,
    object_type: str,
    item,
    actor: User | None,
    next_owner_id: int | None,
) -> int | None:
    if receiver == "actor":
        return actor.id if actor else None
    if receiver == "next_handler":
        return next_owner_id
    if receiver == "current_handler":
        return getattr(item, "owner_id", None)
    if receiver == "creator":
        return getattr(item, "creator_id", None)
    if receiver == "project_owner":
        return _project_owner_id(db, _project_id_for_item(db, object_type, item))
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unsupported workflow notification receiver")


def _require_bug_close_tasks_complete(db: Session, bug: Bug, validator: dict[str, Any]) -> None:
    task_ids = {
        relation.target_id
        for relation in db.query(ObjectRelation).filter(
            ObjectRelation.source_type == "bug",
            ObjectRelation.source_id == bug.id,
            ObjectRelation.target_type == "task",
            ObjectRelation.relation_type == "linked_task",
        )
    }
    if bug.task_id:
        task_ids.add(bug.task_id)
    if not task_ids:
        return
    tasks = db.query(Task).filter(Task.id.in_(task_ids), Task.deleted == 0).order_by(Task.id.asc()).all()
    blockers = [task for task in tasks if not is_terminal_state(task)]
    if blockers:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "BUG_LINKED_TASKS_UNFINISHED",
                "message": "关联任务未完成，不能关闭缺陷",
            },
        )


def _require_requirement_relations_complete(
    db: Session,
    requirement: Requirement,
    resolved_target_state: WorkflowState | None,
) -> None:
    if not resolved_target_state or resolved_target_state.category != "terminal":
        return
    blocking_tasks = [
        task
        for task in db.query(Task).filter(Task.requirement_id == requirement.id, Task.deleted == 0).all()
        if not is_terminal_state(task)
    ]
    if blocking_tasks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "REQUIREMENT_HAS_UNFINISHED_TASKS",
                "message": "关联任务未完成，不能结束需求",
            },
        )
    blocking_bugs = [
        bug
        for bug in db.query(Bug).filter(Bug.requirement_id == requirement.id, Bug.deleted == 0).all()
        if not is_terminal_state(bug)
    ]
    if blocking_bugs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "REQUIREMENT_HAS_UNCLOSED_BUGS",
                "message": "关联缺陷未关闭，不能结束需求",
            },
        )


def _require_task_descendants_terminal(
    db: Session,
    task: Task,
    resolved_target_state: WorkflowState | None,
) -> None:
    if not resolved_target_state or resolved_target_state.category != "terminal":
        return
    from app.services.task_hierarchy_service import list_descendants

    blockers = [
        descendant
        for descendant in list_descendants(db, task.id, for_update=True)
        if not is_terminal_state(descendant)
    ]
    if blockers:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_DESCENDANTS_NOT_TERMINAL",
                "message": "存在未结束子任务，当前任务无法完成或取消。",
                "counts": {"task": len(blockers)},
                "blockers": [
                    {
                        "id": blocker.id,
                        "title": blocker.title,
                        "status_name": blocker.status_name,
                        "parent_task_id": blocker.parent_task_id,
                    }
                    for blocker in blockers
                ],
            },
        )


def ensure_iteration_items_complete(db: Session, iteration_id: int) -> None:
    requirements = db.query(Requirement).filter(Requirement.iteration_id == iteration_id, Requirement.deleted == 0).with_for_update().all()
    blockers: dict[str, list] = {
        "requirement": [item for item in requirements if not is_terminal_state(item)],
        "task": [],
        "bug": [],
        "test_run": [],
    }
    tasks = db.query(Task).filter(Task.iteration_id == iteration_id, Task.deleted == 0).with_for_update().all()
    blockers["task"] = [item for item in tasks if not is_terminal_state(item)]
    bugs = db.query(Bug).filter(Bug.iteration_id == iteration_id, Bug.deleted == 0).with_for_update().all()
    blockers["bug"] = [item for item in bugs if not is_terminal_state(item)]
    requirement_ids = [item.id for item in requirements]
    if requirement_ids:
        test_cases = (
            db.query(TestCase)
            .filter(TestCase.requirement_id.in_(requirement_ids), TestCase.deleted == 0)
            .with_for_update()
            .all()
        )
        blocking_test_cases = [item for item in test_cases if item.last_execute_result != "passed"]
        if blocking_test_cases:
            blockers["test_case"] = blocking_test_cases
    test_runs = db.query(TestRun).filter(TestRun.iteration_id == iteration_id, TestRun.deleted == 0).with_for_update().all()
    blockers["test_run"] = [item for item in test_runs if not _test_run_is_terminal(item)]
    if any(blockers.values()):
        items = []
        for object_type, rows in blockers.items():
            for item in rows:
                test_case_status = (
                    "未执行" if item.last_execute_time is None
                    else "通过" if item.last_execute_result == "passed"
                    else "未通过"
                ) if object_type == "test_case" else None
                items.append(
                    {
                        "object_type": object_type,
                        "id": item.id,
                        "title": getattr(item, "title", None) or getattr(item, "name", None),
                        "status_name": test_case_status or getattr(item, "status_name", None) or getattr(item, "status", None),
                        "owner_id": getattr(item, "owner_id", None) or getattr(item, "test_owner_id", None) or getattr(item, "default_tester_id", None),
                    }
                )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "ITERATION_HAS_OPEN_ITEMS",
                "message": "存在未完成事项，无法结束迭代",
                "counts": {key: len(value) for key, value in blockers.items()},
                "items": items,
            },
        )


def _require_project_items_complete(db: Session, project_id: int) -> None:
    iterations = (
        db.query(Iteration)
        .join(IterationProject, IterationProject.iteration_id == Iteration.id)
        .filter(
            IterationProject.project_id == project_id,
            Iteration.deleted == 0,
        )
        .all()
    )
    blocking_messages: list[str] = []
    if any(not is_terminal_state(item) for item in iterations):
        blocking_messages.append("iteration")
    requirements = db.query(Requirement).filter(Requirement.project_id == project_id, Requirement.deleted == 0).all()
    if any(not is_terminal_state(item) for item in requirements):
        blocking_messages.append("requirement")
    tasks = db.query(Task).filter(Task.project_id == project_id, Task.deleted == 0).all()
    if any(not is_terminal_state(item) for item in tasks):
        blocking_messages.append("task")
    bugs = db.query(Bug).filter(Bug.project_id == project_id, Bug.deleted == 0).all()
    if any(not is_terminal_state(item) for item in bugs):
        blocking_messages.append("bug")
    test_runs = db.query(TestRun).filter(TestRun.project_id == project_id, TestRun.deleted == 0).all()
    if any(not _test_run_is_terminal(item) for item in test_runs):
        blocking_messages.append("test run")
    if blocking_messages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Project has unfinished {', '.join(blocking_messages)} blockers",
        )


def _test_run_is_terminal(test_run: TestRun) -> bool:
    return test_run.status in {"finished", "completed", "canceled", "closed"}


def _next_owner_resolution(
    db: Session,
    object_type: str,
    item,
    transition: WorkflowTransition,
    request: WorkflowTransitionExecuteRequest,
    actor: User | None,
    transition_action_key: str,
) -> dict[str, Any]:
    rule = {**(transition.handler_rule or {}), "_transition_id": transition.id, "_role_purpose": "target"}
    original_owner_id = getattr(item, "owner_id", None)
    component_route = resolve_component_transition_route(db, object_type, item, transition)
    if component_route is not None:
        component_result = _component_next_owner_resolution(component_route, original_owner_id, request)
        if component_result is not None:
            return component_result
    if object_type == "bug" and transition_action_key == "activate":
        original_owner_eligible, unavailable_reason = _reactivation_handler_eligibility(
            db,
            item,
            original_owner_id,
        )
        recommended_owner_id = original_owner_id if original_owner_eligible else None
        final_owner_id = recommended_owner_id
        source_rule = "eligible_original_handler" if original_owner_eligible else "unassigned"
        manual_override = False
        if request.next_owner_id is not None:
            _ensure_reactivation_handler_eligible(db, item, request.next_owner_id)
            final_owner_id = request.next_owner_id
            if request.next_owner_id != recommended_owner_id:
                source_rule = "manual_override"
                manual_override = True
        allow_unassigned = _transition_allows_unassigned(transition)
        if final_owner_id is None and not allow_unassigned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "UNASSIGNED_NOT_ALLOWED", "message": "Please select an eligible handler"},
            )
        return {
            "previous_owner_id": original_owner_id,
            "source_rule": source_rule,
            "recommended_owner_id": recommended_owner_id,
            "resolved_default_owner_id": recommended_owner_id,
            "final_owner_id": final_owner_id,
            "manual_override": manual_override,
            "manual_override_from_owner_id": recommended_owner_id if manual_override else None,
            "manual_override_to_owner_id": final_owner_id if manual_override else None,
            "original_owner_eligible": original_owner_eligible,
            "original_owner_unavailable_reason": unavailable_reason,
            "allow_unassigned": allow_unassigned,
            "override_reason": request.override_reason or request.payload.get("override_reason"),
        }
    target_type = rule.get("target_type", "keep_current")
    default_owner_id, source_rule = _resolve_handler_source(
        db,
        object_type,
        item,
        target_type,
        rule,
        original_owner_id,
        actor,
        request,
        transition_action_key,
    )
    if default_owner_id is None:
        for fallback in _handler_fallback_chain(rule):
            default_owner_id, source_rule = _resolve_handler_source(
                db,
                object_type,
                item,
                fallback["type"],
                fallback,
                original_owner_id,
                actor,
                request,
                transition_action_key,
            )
            if default_owner_id is not None:
                source_rule = f"fallback:{source_rule}"
                break

    manual_override = False
    final_owner_id = default_owner_id
    if request.next_owner_id and rule.get("allow_manual_owner"):
        _ensure_manual_owner_allowed(db, _project_id_for_item(db, object_type, item), request.next_owner_id, rule)
        final_owner_id = request.next_owner_id
        manual_override = target_type != "explicit_owner"
        if target_type == "explicit_owner":
            default_owner_id = request.next_owner_id
            source_rule = "explicit_owner"

    return {
        "previous_owner_id": original_owner_id,
        "source_rule": source_rule,
        "resolved_default_owner_id": default_owner_id,
        "final_owner_id": final_owner_id,
        "manual_override": manual_override,
        "override_reason": request.override_reason or request.payload.get("override_reason"),
    }


def _component_next_owner_resolution(
    route: dict[str, Any], original_owner_id: int | None, request: WorkflowTransitionExecuteRequest
) -> dict[str, Any] | None:
    mode = route["next_owner_mode"]
    eligible_ids = route["eligible_manual_owner_ids"]
    if mode == "manual":
        if request.next_owner_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Component route requires a next handler")
        if request.next_owner_id not in eligible_ids:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Next handler is outside component route")
        owner_id = request.next_owner_id
    elif mode == "keep_current":
        owner_id = original_owner_id
    elif mode == "pending_assignment":
        owner_id = None
    elif route["next_owner_id"] is not None:
        owner_id = route["next_owner_id"]
    elif route["fallback_mode"] == "project_rule":
        return None
    elif route["fallback_mode"] == "keep_current":
        owner_id = original_owner_id
    else:
        owner_id = None
    return {
        "previous_owner_id": original_owner_id,
        "source_rule": f"component_route:{route['route_id']}",
        "resolved_default_owner_id": owner_id,
        "final_owner_id": owner_id,
        "manual_override": mode == "manual",
        "override_reason": request.override_reason or request.payload.get("override_reason"),
    }


def _handler_fallback_chain(rule: dict[str, Any]) -> list[dict[str, Any]]:
    configured = rule.get("fallback_chain")
    if isinstance(configured, list):
        result = []
        for item in configured:
            result.append({"type": item} if isinstance(item, str) else dict(item))
        return [item for item in result if item.get("type")]
    fallback_type = rule.get("fallback_type", "keep_current")
    return [
        {
            "type": fallback_type,
            "fixed_user_id": rule.get("fallback_user_id"),
            "_transition_id": rule.get("_transition_id"),
            "_role_purpose": "fallback",
        }
    ]


def _resolve_handler_source(
    db: Session,
    object_type: str,
    item,
    source_type: str,
    config: dict[str, Any],
    original_owner_id: int | None,
    actor: User | None,
    request: WorkflowTransitionExecuteRequest,
    transition_action_key: str,
) -> tuple[int | None, str]:
    project_id = _project_id_for_item(db, object_type, item)
    if source_type == "keep_current":
        return original_owner_id, source_type
    if source_type == "none":
        return None, source_type
    if source_type == "actor":
        return (actor.id if actor else original_owner_id), source_type
    if source_type == "explicit_owner":
        return (request.next_owner_id or original_owner_id), source_type
    if source_type == "creator":
        return getattr(item, "creator_id", None), source_type
    if source_type == "last_resolver" and object_type == "bug":
        return _last_bug_resolver_id(db, item), source_type
    if source_type == "previous_handler":
        return _previous_handler_id(db, object_type, item, original_owner_id), source_type
    if source_type in {"project_role", "fixed_role"}:
        role_ids = [role_id for (role_id,) in db.query(WorkflowTransitionRole.role_id).filter(
            WorkflowTransitionRole.transition_id == config.get("_transition_id"),
            WorkflowTransitionRole.purpose == config.get("_role_purpose", "target"),
        ).all()]
        if role_ids:
            member = db.query(ProjectMember).join(User, User.id == ProjectMember.user_id).filter(
                ProjectMember.project_id == project_id,
                ProjectMember.role_id.in_(role_ids),
                User.deleted == 0,
                User.is_active.is_(True),
            ).order_by(ProjectMember.sort_order.asc(), ProjectMember.id.asc()).first()
            return (member.user_id if member else None), f"{source_type}:role_ids"
        return None, f"{source_type}:role_ids"
    if source_type == "project_owner":
        return _project_owner_id(db, project_id), source_type
    if source_type == "fixed_user":
        return config.get("fixed_user_id"), source_type
    if source_type == "requirement_owner":
        requirement = _task_requirement(db, item) if object_type == "task" else None
        return (requirement.owner_id if requirement else None), source_type
    if source_type == "source_owner" and object_type == "task":
        return _task_source_owner_id(db, item), source_type
    if source_type == "test_executor" and object_type == "bug":
        return _bug_test_executor_id(db, item), source_type
    if source_type == "test_case_default_tester" and object_type == "bug":
        test_case = _bug_test_case(db, item)
        return (test_case.default_tester_id if test_case else None), source_type
    if source_type == "bug_verifier" and object_type == "bug":
        return _bug_verifier_owner(db, item, config)
    if source_type == "bug_verifier_if_pending_verification" and object_type == "bug":
        routes_to_verifier = transition_action_key == "submit_verification"
        if not routes_to_verifier and getattr(item, "bug_type", None):
            routes_to_verifier = not get_enabled_bug_type(db, str(item.bug_type)).is_real_bug
        if not routes_to_verifier:
            return original_owner_id, "keep_current"
        return _bug_verifier_owner(db, item, config)
    if source_type == "task_confirmation" and object_type == "task":
        return _task_confirmation_owner(db, item)
    return original_owner_id, source_type


def _previous_handler_id(db: Session, object_type: str, item, current_owner_id: int | None) -> int | None:
    phase_actions = {
        "task": {"submit_confirmation"},
        "bug": {"submit_verification", "confirm_bug_type", "reclassify_bug_type"},
    }.get(object_type, set())
    operations = (
        db.query(StatusOperationLog)
        .filter(
            StatusOperationLog.object_type == object_type,
            StatusOperationLog.object_id == item.id,
            StatusOperationLog.action.in_(phase_actions),
        )
        .order_by(StatusOperationLog.effective_time.desc(), StatusOperationLog.id.desc())
        .all()
    )
    for operation in operations:
        routing = (operation.selected_values or {}).get("handler_routing")
        if not isinstance(routing, dict):
            continue
        if routing.get("final_owner_id") not in {None, current_owner_id}:
            continue
        previous_owner_id = routing.get("previous_owner_id")
        if previous_owner_id is not None:
            return previous_owner_id
    return None


def _task_confirmation_owner(db: Session, task: Task) -> tuple[int | None, str]:
    if task.task_type == "requirement_implementation":
        requirement = _task_requirement(db, task)
        if requirement and requirement.owner_id:
            return requirement.owner_id, "task_confirmation:requirement_owner"
    if task.task_type == "bug_fix":
        bug = _task_source_bug(db, task)
        if bug and bug.verified_by:
            return bug.verified_by, "task_confirmation:bug_verifier"
    if task.task_type == "test_support":
        owner_id, source = _task_test_owner(db, task)
        if owner_id:
            return owner_id, f"task_confirmation:{source}"
        if task.creator_id:
            return task.creator_id, "task_confirmation:creator"
    if task.task_type == "standalone_operation" and task.creator_id:
        return task.creator_id, "task_confirmation:creator"
    return _project_owner_id(db, _project_id_for_item(db, "task", task)), "task_confirmation:project_owner"


def _bug_verifier_owner(db: Session, bug: Bug, rule: dict[str, Any]) -> tuple[int | None, str]:
    executor_id = _bug_test_executor_id(db, bug)
    if executor_id:
        return executor_id, "bug_verifier:test_executor"
    test_case = _bug_test_case(db, bug)
    if test_case and test_case.default_tester_id:
        return test_case.default_tester_id, "bug_verifier:test_case_default_tester"
    project_tester_id = _project_default_tester_id(db, bug.project_id)
    if project_tester_id:
        return project_tester_id, "bug_verifier:project_tester"
    if rule.get("fixed_user_id"):
        return rule["fixed_user_id"], "bug_verifier:fixed_user"
    return _project_owner_id(db, bug.project_id), "bug_verifier:project_owner"


def _bug_test_case(db: Session, bug: Bug) -> TestCase | None:
    if not bug.test_case_id:
        return None
    return db.query(TestCase).filter(TestCase.id == bug.test_case_id, TestCase.deleted == 0).first()


def _bug_test_executor_id(db: Session, bug: Bug) -> int | None:
    if bug.test_run_id and bug.test_case_id:
        run_case = (
            db.query(TestRunCase)
            .filter(
                TestRunCase.test_run_id == bug.test_run_id,
                TestRunCase.test_case_id == bug.test_case_id,
                TestRunCase.tester_id.isnot(None),
            )
            .order_by(TestRunCase.execute_time.desc(), TestRunCase.id.desc())
            .first()
        )
        if run_case:
            return run_case.tester_id
    if bug.test_case_id:
        execution = (
            db.query(TestCaseExecutionLog)
            .filter(
                TestCaseExecutionLog.test_case_id == bug.test_case_id,
                TestCaseExecutionLog.executor_id.isnot(None),
            )
            .order_by(TestCaseExecutionLog.execute_time.desc(), TestCaseExecutionLog.id.desc())
            .first()
        )
        if execution:
            return execution.executor_id
    return None


def _project_default_tester_id(db: Session, project_id: int | None) -> int | None:
    if not project_id:
        return None
    project = db.query(Project).filter(Project.id == project_id, Project.deleted == 0).first()
    if not project or not project.assignee_rule_config_id:
        return None
    config = db.query(AssigneeRuleConfig).filter(AssigneeRuleConfig.id == project.assignee_rule_config_id).first()
    role_ids = (
        list(config.test_case_tester_role_ids or [])
        + list(config.test_run_owner_role_ids or [])
        if config else []
    )
    return _first_project_member_id_by_role_ids(db, project_id, role_ids)


def _project_owner_id(db: Session, project_id: int | None) -> int | None:
    if not project_id:
        return None
    project = db.query(Project).filter(Project.id == project_id, Project.deleted == 0).first()
    if project and project.owner_id:
        return project.owner_id
    return _first_project_member_id_by_role_ids(
        db,
        project_id,
        list(role_ids_for_capabilities(db, {"project_owner"})),
    )


def _task_requirement(db: Session, task: Task) -> Requirement | None:
    if not task.requirement_id:
        return None
    return db.query(Requirement).filter(Requirement.id == task.requirement_id, Requirement.deleted == 0).first()


def _task_source_bug(db: Session, task: Task) -> Bug | None:
    direct = db.query(Bug).filter(Bug.task_id == task.id, Bug.deleted == 0).order_by(Bug.id.desc()).first()
    if direct:
        return direct
    source_id = _task_source_relation_id(db, task.id, "bug")
    return db.query(Bug).filter(Bug.id == source_id, Bug.deleted == 0).first() if source_id else None


def _task_source_owner_id(db: Session, task: Task) -> int | None:
    requirement = _task_requirement(db, task)
    if requirement and requirement.owner_id:
        return requirement.owner_id
    bug = _task_source_bug(db, task)
    return bug.owner_id if bug else None


def _task_test_owner(db: Session, task: Task) -> tuple[int | None, str]:
    test_run_id = _task_source_relation_id(db, task.id, "test_run")
    if test_run_id:
        test_run = db.query(TestRun).filter(TestRun.id == test_run_id, TestRun.deleted == 0).first()
        if test_run and test_run.test_owner_id:
            return test_run.test_owner_id, "test_owner"
    test_case_id = _task_source_relation_id(db, task.id, "test_case")
    if test_case_id:
        execution = (
            db.query(TestCaseExecutionLog)
            .filter(TestCaseExecutionLog.test_case_id == test_case_id, TestCaseExecutionLog.executor_id.isnot(None))
            .order_by(TestCaseExecutionLog.execute_time.desc(), TestCaseExecutionLog.id.desc())
            .first()
        )
        if execution:
            return execution.executor_id, "test_executor"
        test_case = db.query(TestCase).filter(TestCase.id == test_case_id, TestCase.deleted == 0).first()
        if test_case and test_case.default_tester_id:
            return test_case.default_tester_id, "test_case_default_tester"
    return None, "test_owner"


def _task_source_relation_id(db: Session, task_id: int, source_type: str) -> int | None:
    relation = (
        db.query(ObjectRelation)
        .filter(
            ObjectRelation.source_type == source_type,
            ObjectRelation.target_type == "task",
            ObjectRelation.target_id == task_id,
            ObjectRelation.relation_type == "linked_task",
        )
        .order_by(ObjectRelation.id.desc())
        .first()
    )
    return relation.source_id if relation else None


def _first_project_member_id_by_role_ids(db: Session, project_id: int | None, role_ids: list[int]) -> int | None:
    if not project_id or not role_ids:
        return None
    for role_id in role_ids:
        member = (
            db.query(ProjectMember)
            .join(User, User.id == ProjectMember.user_id)
            .filter(
                ProjectMember.project_id == project_id,
                ProjectMember.role_id == role_id,
                User.deleted == 0,
                User.is_active.is_(True),
            )
            .order_by(ProjectMember.sort_order.asc(), ProjectMember.id.asc())
            .first()
        )
        if member:
            return member.user_id
    return None


def _ensure_project_member(db: Session, project_id: int | None, user_id: int) -> None:
    if not project_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Project is required")
    if not db.query(ProjectMember).filter(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Next handler is not a project member")


def _ensure_manual_owner_allowed(db: Session, project_id: int | None, user_id: int, rule: dict[str, Any]) -> None:
    _ensure_project_member(db, project_id, user_id)
    if user_id not in _eligible_manual_assignee_ids(db, project_id=project_id, rule=rule):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Next handler role is not allowed")


def _defer_requirement_links(db: Session, requirement: Requirement, payload: dict[str, Any], actor: User | None) -> None:
    target_iteration_id = getattr(requirement, "_transition_target_iteration_id", None)
    if target_iteration_id is None:
        target_iteration_id = _request_target_iteration_id(payload)
    if target_iteration_id is None:
        target_iteration_id = fallback_iteration_for_project(
            db, requirement.project_id, exclude_iteration_id=requirement.iteration_id
        ).id
    if requirement.iteration_id == target_iteration_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target iteration cannot be current iteration")
    locked_iterations = getattr(requirement, "_transition_locked_iterations", {})
    tasks = (
        db.query(Task)
        .filter(Task.requirement_id == requirement.id, Task.deleted == 0)
        .order_by(Task.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    test_cases = (
        db.query(TestCase)
        .filter(TestCase.requirement_id == requirement.id, TestCase.deleted == 0)
        .order_by(TestCase.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    required_iteration_ids = {
        iteration_id
        for iteration_id in (
            requirement.iteration_id,
            target_iteration_id,
            *(task.iteration_id for task in tasks),
            *(test_case.iteration_id for test_case in test_cases),
        )
        if iteration_id is not None
    }
    if not required_iteration_ids.issubset(locked_iterations):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ITERATION_STATE_CONFLICT",
                "message": "Iteration membership changed during defer; refresh and retry",
            },
        )
    for iteration in locked_iterations.values():
        ensure_iteration_mutable(iteration)
    target_scope = iteration_scoped_project_ids(db, target_iteration_id)
    for item in (requirement, *tasks, *test_cases):
        if item.project_id not in target_scope:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{type(item).__name__} is outside target iteration scope",
            )

    from_iteration_id = requirement.iteration_id
    actor_id = actor.id if actor else None
    move_work_item_to_iteration(
        db,
        requirement,
        target_iteration_id,
        actor_id=actor_id,
        reason="deferred",
    )
    for task in tasks:
        move_work_item_to_iteration(
            db,
            task,
            target_iteration_id,
            actor_id=actor_id,
            reason="deferred",
        )
        if not is_terminal_state(task):
            definition = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == task.workflow_definition_id).first()
            if definition and definition.initial_state_id:
                task.current_state_id = definition.initial_state_id
    for test_case in test_cases:
        test_case.iteration_id = target_iteration_id

    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            action="defer",
            object_type="requirement",
            object_id=requirement.id,
            before_data={
                "iteration_id": from_iteration_id,
                "current_state_id": requirement.current_state_id,
                "status_name": requirement.status_name,
            },
            after_data={"iteration_id": target_iteration_id},
        )
    )


def _ensure_iteration_scope(db: Session, project_id: int | None, iteration_id: int) -> None:
    if not project_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Project is required")
    iteration = db.query(Iteration).filter(Iteration.id == iteration_id, Iteration.deleted == 0).first()
    if not iteration:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Iteration not found")
    if is_terminal_state(iteration):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Iteration is completed or canceled")
    scoped_project_ids = {row.project_id for row in db.query(IterationProject).filter(IterationProject.iteration_id == iteration_id).all()}
    if project_id not in scoped_project_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Iteration is not in project scope")


def _project_id_for_item(db: Session, object_type: str, item) -> int | None:
    return cached_runtime_value(
        db,
        "item_project_id",
        (object_type, item.id),
        lambda: _project_id_for_item_uncached(db, object_type, item),
    )


def _project_id_for_item_uncached(db: Session, object_type: str, item) -> int | None:
    if object_type == "project":
        return item.id
    if object_type == "iteration":
        row = db.query(IterationProject).filter(IterationProject.iteration_id == item.id).order_by(IterationProject.id.asc()).first()
        return row.project_id if row else None
    return getattr(item, "source_project_id", None) or getattr(item, "project_id", None)


def _object_type_for_item(item) -> str:
    for object_type, model in MODEL_BY_TYPE.items():
        if isinstance(item, model):
            return object_type
    raise KeyError(type(item))


def _owner_user(db: Session, owner_id: int | None) -> User | None:
    if not owner_id:
        return None
    return db.query(User).filter(User.id == owner_id).first()


def _last_bug_resolver_id(db: Session, item) -> int | None:
    if getattr(item, "resolved_by", None):
        return item.resolved_by
    operation = (
        db.query(StatusOperationLog)
        .filter(
            StatusOperationLog.object_type == "bug",
            StatusOperationLog.object_id == getattr(item, "id", None),
            StatusOperationLog.action == "resolve",
            StatusOperationLog.actor_id.isnot(None),
        )
        .order_by(StatusOperationLog.effective_time.desc(), StatusOperationLog.id.desc())
        .first()
    )
    return operation.actor_id if operation else None


def _split_csv(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _status_payload(request: WorkflowTransitionExecuteRequest) -> StatusOperationCreate:
    payload = request.payload or {}
    selected_values = _selected_values(request)
    return StatusOperationCreate(
        effective_time=_parse_effective_time(payload),
        reason=payload.get("reason"),
        remark=payload.get("remark"),
        target_iteration_id=payload.get("target_iteration_id") or payload.get("iteration_id"),
        delegate_reason=request.delegate_reason,
        selected_values=selected_values or None,
        default_target_status=payload.get("default_target_status"),
        resolved_target_status=payload.get("resolved_target_status"),
        override_reason=request.override_reason or payload.get("override_reason"),
    )


def _parse_effective_time(payload: dict[str, Any]):
    value = payload.get("effective_time")
    if not value or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _append_remark(remark: str | None, addition: str) -> str:
    return f"{remark}; {addition}" if remark else addition
