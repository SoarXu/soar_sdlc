"""Record which commits were reviewed together, including older latest-only rounds."""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.jenkins_service import enqueue_automatic

from app.models.devops import (
    DevopsCodeReviewTask,
    DevopsCommit,
    DevopsCommitLink,
    DevopsRepository,
    WorkItemReviewCommit,
    WorkItemReviewRound,
)
from app.models.devops_integration import RepositoryLink


def project_review_commits(db: Session, project_id: int, kind: str, item_id: int, *, ids=None, linked_by=None):
    """Return eligible Git commits without loading their diffs. Explicit selections keep their order."""
    query = (db.query(DevopsCommit.id, DevopsCommit.repository_id)
             .join(DevopsCommitLink, DevopsCommitLink.commit_id == DevopsCommit.id)
             .join(RepositoryLink, RepositoryLink.repository_id == DevopsCommit.repository_id)
             .join(DevopsRepository, DevopsRepository.id == DevopsCommit.repository_id)
             .filter(DevopsCommitLink.object_type == kind, DevopsCommitLink.object_id == item_id,
                     DevopsCommit.is_merge_only.is_(False),
                     RepositoryLink.project_id == project_id, RepositoryLink.enabled.is_(True),
                     DevopsRepository.deleted == 0, DevopsRepository.enabled == 1, DevopsCommit.deleted == 0))
    if ids is not None:
        found = dict(query.filter(DevopsCommit.id.in_(ids)).all())
        return {i: found[i] for i in ids if i in found}
    if linked_by is not None:
        query = query.filter(DevopsCommitLink.create_time <= linked_by, RepositoryLink.create_time <= linked_by)
    commits = query.order_by(DevopsCommit.committed_at, DevopsCommit.id).all()
    history = reviews_for_commits(db, [row.id for row in commits])
    result = {}
    for row in commits:
        previous = history.get(row.id, {}).get((kind, item_id))
        if previous is None or previous.status == "rejected":
            result[row.id] = row.repository_id
    return result


def round_commit_ids(db: Session, review: WorkItemReviewRound) -> list[int]:
    rows = (
        db.query(WorkItemReviewCommit.commit_id)
        .filter_by(review_round_id=review.id)
        .order_by(WorkItemReviewCommit.sort_order, WorkItemReviewCommit.id)
        .all()
    )
    ids = [row.commit_id for row in rows]
    if review.latest_commit_id and review.latest_commit_id not in ids:
        ids.append(review.latest_commit_id)
    return ids


def attach_commit(db: Session, review: WorkItemReviewRound, commit_id: int) -> None:
    attach_commits(db, review, [commit_id])


def attach_commits(db: Session, review: WorkItemReviewRound, commit_ids: list[int]) -> None:
    if not commit_ids:
        return
    snapshots = (
        db.query(WorkItemReviewCommit.commit_id, WorkItemReviewCommit.sort_order)
        .filter_by(review_round_id=review.id)
        .all()
    )
    known = {row.commit_id for row in snapshots}
    position = max((row.sort_order for row in snapshots), default=-1) + 1
    # Older rounds only kept the latest ID. Preserve it before advancing the pointer.
    for candidate in (review.latest_commit_id, *commit_ids):
        if candidate is None or candidate in known:
            continue
        db.add(WorkItemReviewCommit(review_round_id=review.id, commit_id=candidate, sort_order=position))
        position += 1
        known.add(candidate)
        review.latest_commit_id = candidate
    db.flush()


def reviews_for_commits(db: Session, commit_ids: list[int]) -> dict[int, dict[tuple[str, int], WorkItemReviewRound]]:
    if not commit_ids:
        return {}
    snapshots = select(WorkItemReviewCommit.commit_id, WorkItemReviewCommit.review_round_id).where(
        WorkItemReviewCommit.commit_id.in_(commit_ids)
    )
    latest = select(WorkItemReviewRound.latest_commit_id, WorkItemReviewRound.id).where(
        WorkItemReviewRound.latest_commit_id.in_(commit_ids)
    )
    membership = snapshots.union(latest).subquery()
    rows = (
        db.query(membership.c.commit_id, WorkItemReviewRound)
        .join(WorkItemReviewRound, WorkItemReviewRound.id == membership.c.review_round_id)
        .order_by(WorkItemReviewRound.id)
    )
    result = defaultdict(dict)
    for commit_id, review in rows:
        result[commit_id][(review.object_type, review.object_id)] = review
    return result


def review_result(reviews: list[WorkItemReviewRound]) -> tuple[str, WorkItemReviewRound | None]:
    rejected = [review for review in reviews if review.status == "rejected"]
    if rejected:
        return "rejected", max(rejected, key=_decision_order)
    if not reviews or any(review.status != "approved" for review in reviews):
        return "pending", None
    return "approved", max(reviews, key=_decision_order)


def _decision_order(review: WorkItemReviewRound) -> tuple[datetime, int]:
    return review.decision_at or datetime.min, review.id


def sync_commit_reviews(db: Session, review: WorkItemReviewRound, project_id: int) -> None:
    commit_ids = round_commit_ids(db, review)
    if not commit_ids:
        return
    db.flush()
    commits = (
        db.query(DevopsCommit)
        .filter(DevopsCommit.id.in_(commit_ids), DevopsCommit.deleted == 0)
        .order_by(DevopsCommit.id)
        .with_for_update()
        .all()
    )
    reviews = reviews_for_commits(db, commit_ids)
    tasks = {
        task.commit_id: task
        for task in db.query(DevopsCodeReviewTask).filter(DevopsCodeReviewTask.commit_id.in_(commit_ids))
    }
    for commit in commits:
        commit.review_status, decision = review_result(list(reviews[commit.id].values()))
        commit.reviewer_id = decision.decision_by_id if decision else None
        commit.review_time = decision.decision_at if decision else None
        commit.review_remark = decision.remark if decision else None
        if commit.review_status == "approved":
            enqueue_automatic(db, commit, "approved", project_id=project_id)
        task = tasks.get(commit.id)
        if task:
            task.status = commit.review_status
            task.finish_time = commit.review_time
