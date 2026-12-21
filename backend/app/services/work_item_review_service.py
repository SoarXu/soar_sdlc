from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.bug import Bug
from app.models.devops import DevopsCommit, DevopsCommitLink, WorkItemReviewRound
from app.models.devops_integration import DeliveryAction, RepositoryLink
from app.models.project_member import ProjectMember
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.user import User
from app.models.workflow_definition import WorkflowTransition
from app.services import workflow_runtime_service
from app.services.default_workflow_template_service import reconcile_legacy_review_handler
from app.services.repository_access import record
from app.services.review_commit_service import (
    attach_commit, attach_commits, project_review_commits, reviews_for_commits, round_commit_ids, sync_commit_reviews,
)
from app.views.workflow_runtime_view import WorkflowTransitionExecuteRequest


MODEL_BY_TYPE = {"requirement": Requirement, "task": Task, "bug": Bug}
DEVELOPMENT_STATE_NAMES = {"处理中", "修复中"}
_UNSPECIFIED = object()


def trigger_linked_work_item_reviews(
    db: Session,
    commit: DevopsCommit,
    links: list[dict[str, int | str]],
) -> list[WorkItemReviewRound]:
    result = []
    previous = reviews_for_commits(db, [commit.id]).get(commit.id, {})
    for link in links:
        object_type = str(link["object_type"])
        object_id = int(link["object_id"])
        if (object_type, object_id) in previous:
            continue
        item = _get_item(db, object_type, object_id)
        if not item:
            continue
        actor = _transition_actor(db, item)
        if actor is None:
            continue
        try:
            result.append(submit_work_item_review(db, object_type, object_id, actor, commit=commit))
        except HTTPException:
            continue
    return result


def submit_work_item_review(
    db: Session,
    object_type: str,
    object_id: int,
    actor: User | None,
    *,
    commit: DevopsCommit | None = None,
) -> WorkItemReviewRound:
    item = _get_item(db, object_type, object_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到工作项")
    active_round = _active_round(db, object_type, object_id)
    if active_round:
        if commit is not None:
            attach_commit(db, active_round, commit.id)
        return active_round

    transition = _submit_review_transition(db, item)
    if not transition:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前状态不可提交评审")
    # The workflow owns assignment, including component routing and fallback rules.
    # Keep routing, reviewer validation, and round creation atomic even when a Git
    # trigger catches the error and continues processing other linked work items.
    with db.begin_nested():
        reconcile_legacy_review_handler(db, transition, object_type)
        workflow_runtime_service._execute_transition(
            db,
            object_type,
            item,
            WorkflowTransitionExecuteRequest(transition_id=transition.id),
            actor,
            commit=False,
            allow_system_action=True,
        )
        reviewer = _active_project_reviewer(db, item)
        if reviewer is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="工作流未分配到可用的评审人，请检查提交评审的处理人规则及项目成员配置",
            )
        if not _review_permissions_allowed(db, object_type, item, reviewer):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="工作流分配的评审人无评审权限，请检查评审通过和评审驳回的角色配置",
            )
        review_round = WorkItemReviewRound(
            object_type=object_type,
            object_id=object_id,
            latest_commit_id=commit.id if commit else None,
            reviewer_id=reviewer.id,
            status="open",
            active_key="open",
        )
        db.add(review_round)
        db.flush()
        if commit is not None:
            attach_commit(db, review_round, commit.id)
    return review_round


def decide_review_round(
    db: Session,
    review_round_id: int,
    decision: str,
    remark: str | None,
    actor: User | None,
    *,
    expected_commit_id: int | None | object = _UNSPECIFIED,
) -> WorkItemReviewRound:
    review_round = db.get(WorkItemReviewRound, review_round_id)
    if not review_round:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到工作项评审记录")
    # Match the item -> round lock order used when attaching a new Git commit.
    item = _get_item(db, review_round.object_type, review_round.object_id)
    db.refresh(review_round, with_for_update=True)
    if review_round.status != "open":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该工作项评审已完成")
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="不支持的评审决定")
    if decision == "reject" and not (remark or "").strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="评审不通过时必须填写原因")

    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到被评审的工作项")
    action_key = "approve_review" if decision == "approve" else "reject_review"
    if not _can_review(db, review_round.object_type, item, actor, action_key=action_key):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅具有当前工作流对应评审权限的用户可以进行代码评审")
    if expected_commit_id is not _UNSPECIFIED and review_round.latest_commit_id != expected_commit_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="评审期间有新提交，请重新打开评审查看最新代码")
    transition = (
        db.query(WorkflowTransition)
        .filter(
            WorkflowTransition.definition_id == item.workflow_definition_id,
            WorkflowTransition.from_state_id == item.current_state_id,
            WorkflowTransition.action_key == action_key,
            WorkflowTransition.enabled.is_(True),
        )
        .first()
    )
    if not transition:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前状态不可执行评审流转")
    workflow_runtime_service._execute_transition(
        db,
        review_round.object_type,
        item,
        WorkflowTransitionExecuteRequest(transition_id=transition.id, payload={"reason": remark} if remark else {}),
        actor,
        commit=False,
    )
    review_round.status = "approved" if decision == "approve" else "rejected"
    review_round.active_key = None
    review_round.decision_by_id = actor.id
    review_round.decision_at = datetime.now()
    review_round.remark = remark
    sync_commit_reviews(db, review_round, item.project_id)
    db.commit()
    db.refresh(review_round)
    return review_round


def get_review_context(
    db: Session,
    object_type: str,
    object_id: int,
    actor: User | None,
) -> dict:
    item = _get_item(db, object_type, object_id)
    review_round = _active_round(db, object_type, object_id)
    if not item or (not review_round and not _has_review_decisions(db, item)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到待评审的工作项")
    if not _can_review(db, object_type, item, actor):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅具有当前工作流评审权限的用户可以查看代码评审")

    recovering = review_round is None
    if recovering:
        review_round = WorkItemReviewRound(
            object_type=object_type,
            object_id=object_id,
            reviewer_id=actor.id,
            status="open",
            active_key="open",
        )
        db.add(review_round)
        db.flush()
    ids = round_commit_ids(db, review_round)
    # Old workbench submissions lacked both a snapshot and the review.submit audit
    # entry. New empty rounds are intentional and must stay empty even for same-second pushes.
    if not ids and (recovering or not db.query(DeliveryAction.id).filter(
        DeliveryAction.project_id == item.project_id, DeliveryAction.action == "review.submit",
        DeliveryAction.details["review_id"].as_integer() == review_round.id,
    ).first()):
        commits = project_review_commits(db, item.project_id, object_type, object_id, linked_by=review_round.create_time)
        ids = list(commits)
        if recovering and not ids:
            legacy_id = _latest_unbound_commit_id(db, object_type, object_id)
            if legacy_id:
                ids = [legacy_id]
        if ids:
            attach_commits(db, review_round, ids)
            record(db, item.project_id, commits.get(ids[0]), actor, "review.recover",
                   review_id=review_round.id, commit_ids=ids)
            recovering = True
    if recovering:
        db.commit()
        db.refresh(review_round)

    by_id = {
        row.id: row
        for row in db.query(DevopsCommit).filter(DevopsCommit.id.in_(ids), DevopsCommit.deleted == 0)
    } if ids else {}
    commit = by_id.get(review_round.latest_commit_id)
    diff_text = commit.diff_text if commit else None
    diff_json = commit.diff_json if commit else None
    return {
        "review_round": review_round,
        "commits": [by_id[commit_id] for commit_id in ids if commit_id in by_id],
        "commit": commit,
        "diff_text": diff_text,
        "diff_json": diff_json,
        "has_diff": bool((diff_text or "").strip() or diff_json),
    }


def list_open_review_rounds(db: Session, reviewer_id: int) -> list[WorkItemReviewRound]:
    actor = db.get(User, reviewer_id)
    if not actor or actor.deleted or not actor.is_active:
        return []
    rounds = (
        db.query(WorkItemReviewRound)
        .filter(
            WorkItemReviewRound.status == "open",
        )
        .order_by(WorkItemReviewRound.update_time.desc(), WorkItemReviewRound.id.desc())
        .all()
    )
    result = []
    for review_round in rounds:
        model = MODEL_BY_TYPE.get(review_round.object_type)
        if model is None:
            continue
        item = db.query(model).filter(model.id == review_round.object_id, model.deleted == 0).first()
        if item and _can_review(db, review_round.object_type, item, actor):
            result.append(review_round)
    return result


def _get_item(db: Session, object_type: str, object_id: int):
    model = MODEL_BY_TYPE.get(object_type)
    if not model:
        return None
    return db.query(model).filter(model.id == object_id, model.deleted == 0).with_for_update().first()


def _active_round(db: Session, object_type: str, object_id: int) -> WorkItemReviewRound | None:
    return (
        db.query(WorkItemReviewRound)
        .filter(
            WorkItemReviewRound.object_type == object_type,
            WorkItemReviewRound.object_id == object_id,
            WorkItemReviewRound.status == "open",
        )
        .with_for_update()
        .first()
    )


def _submit_review_transition(db: Session, item) -> WorkflowTransition | None:
    transition = (
        db.query(WorkflowTransition)
        .filter(
            WorkflowTransition.definition_id == item.workflow_definition_id,
            WorkflowTransition.from_state_id == item.current_state_id,
            WorkflowTransition.action_key == "submit_review",
            WorkflowTransition.enabled.is_(True),
        )
        .first()
    )
    return transition


def _transition_actor(db: Session, item) -> User | None:
    owner_id = getattr(item, "owner_id", None)
    if not owner_id:
        return None
    return db.query(User).filter(User.id == owner_id, User.deleted == 0, User.is_active.is_(True)).first()


def _active_project_reviewer(db: Session, item, reviewer_id: int | None = None) -> User | None:
    return (
        db.query(User)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .filter(
            User.id == (reviewer_id if reviewer_id is not None else getattr(item, "owner_id", None)),
            ProjectMember.project_id == getattr(item, "project_id", None),
            User.deleted == 0,
            User.is_active.is_(True),
        )
        .first()
    )


def _review_permissions_allowed(db: Session, object_type: str, item, actor: User) -> bool:
    transitions = db.query(WorkflowTransition).filter(
        WorkflowTransition.definition_id == item.workflow_definition_id,
        WorkflowTransition.from_state_id == item.current_state_id,
        WorkflowTransition.action_key.in_({"approve_review", "reject_review"}),
        WorkflowTransition.enabled.is_(True),
    ).all()
    return (
        {transition.action_key for transition in transitions} == {"approve_review", "reject_review"}
        and all(workflow_runtime_service._can_see_transition(db, object_type, item, transition, actor)
                for transition in transitions)
    )


def _can_review(
    db: Session, object_type: str, item, actor: User | None, *, action_key: str | None = None,
) -> bool:
    # Assignment records who originally received the review, not who may act now.
    # Use the same current identity/role and handler rules as workflow execution.
    if not actor or actor.deleted or not actor.is_active:
        return False
    transitions = db.query(WorkflowTransition).filter(
        WorkflowTransition.definition_id == item.workflow_definition_id,
        WorkflowTransition.from_state_id == item.current_state_id,
        WorkflowTransition.action_key.in_({action_key} if action_key else {"approve_review", "reject_review"}),
        WorkflowTransition.enabled.is_(True),
    ).all()
    return any(
        workflow_runtime_service._can_see_transition(db, object_type, item, transition, actor)
        for transition in transitions
    )


def _has_review_decisions(db: Session, item) -> bool:
    action_keys = {
        row.action_key
        for row in db.query(WorkflowTransition.action_key)
        .filter(
            WorkflowTransition.definition_id == item.workflow_definition_id,
            WorkflowTransition.from_state_id == item.current_state_id,
            WorkflowTransition.action_key.in_({"approve_review", "reject_review"}),
            WorkflowTransition.enabled.is_(True),
        )
        .all()
    }
    return action_keys == {"approve_review", "reject_review"}


def _latest_unbound_commit_id(db: Session, object_type: str, object_id: int) -> int | None:
    row = (
        db.query(DevopsCommit.id)
        .join(DevopsCommitLink, DevopsCommitLink.commit_id == DevopsCommit.id)
        .outerjoin(RepositoryLink, RepositoryLink.repository_id == DevopsCommit.repository_id)
        .filter(
            RepositoryLink.id.is_(None),
            DevopsCommitLink.object_type == object_type,
            DevopsCommitLink.object_id == object_id,
            DevopsCommit.deleted == 0,
        )
        .order_by(DevopsCommit.committed_at.desc(), DevopsCommit.id.desc())
        .first()
    )
    return row.id if row else None
