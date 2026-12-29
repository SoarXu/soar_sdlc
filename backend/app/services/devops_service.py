from collections import defaultdict
from datetime import datetime
import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, tuple_
from sqlalchemy.orm import Session, defer

from app.models.bug import Bug
from app.models.devops import (
    DevopsCodeReviewTask,
    DevopsCommit,
    DevopsCommitLink,
    DevopsJenkinsBuild,
    DevopsJenkinsJob,
    DevopsRepository,
    WorkItemReviewRound,
)
from app.models.jenkins import JenkinsBinding
from app.models.requirement import Requirement
from app.models.task import Task
from app.models.user import User
from app.services.commit_history_service import apply_git_metadata
from app.services.jenkins_service import enqueue_automatic, latest_build_statuses, verified_push_jobs
from app.services.project_team_service import default_tech_lead_id
from app.services.repository_access import check_project, find_link, scope_repositories
from app.models.devops_integration import RepositoryLink
from app.services.review_commit_service import review_result, reviews_for_commits
from app.services.work_item_review_service import trigger_linked_work_item_reviews
from app.views.devops_view import (
    DevopsCommitIngest,
    DevopsJenkinsBuildCreate,
    DevopsRepositoryCreate,
    DevopsRepositoryUpdate,
    DevopsReviewRequest,
)

REFERENCE_PATTERNS = (
    ("requirement", re.compile(r"(?:REQ|REQUIREMENT)[-#:]?(\d+)", re.IGNORECASE)),
    ("task", re.compile(r"(?:TASK)[-#:]?(\d+)", re.IGNORECASE)),
    ("bug", re.compile(r"(?:BUG)[-#:]?(\d+)", re.IGNORECASE)),
)


def list_repositories(db: Session, actor=None) -> list[DevopsRepository]:
    query = db.query(DevopsRepository).filter(DevopsRepository.deleted == 0).order_by(DevopsRepository.id.desc())
    return scope_repositories(db, query, DevopsRepository.id, actor).all()


def create_repository(db: Session, payload: DevopsRepositoryCreate) -> DevopsRepository:
    repo = DevopsRepository(**payload.model_dump())
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


def update_repository(db: Session, repository_id: int, payload: DevopsRepositoryUpdate) -> DevopsRepository:
    repo = _get_repository(db, repository_id)
    if find_link(db, repo.id):
        raise HTTPException(409, "已接入的仓库请从项目关联中管理")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(repo, field, value)
    db.commit()
    db.refresh(repo)
    return repo


def delete_repository(db: Session, repository_id: int) -> None:
    repo = _get_repository(db, repository_id)
    if find_link(db, repo.id):
        raise HTTPException(409, "仓库已关联项目，请停用关联以保留交付历史")
    repo.deleted = 1
    repo.delete_time = datetime.now()
    db.commit()


def create_jenkins_build(db: Session, payload: DevopsJenkinsBuildCreate) -> DevopsJenkinsBuild:
    if payload.job_id and db.query(JenkinsBinding).filter_by(job_id=payload.job_id).first():
        raise HTTPException(409, "已关联的 Job 通过 Jenkins 接口同步构建记录")
    data = payload.model_dump()
    data["commit_id"] = _commit_id_for_sha(db, data.get("commit_sha"))
    build = (
        db.query(DevopsJenkinsBuild)
        .filter(
            DevopsJenkinsBuild.job_id == data.get("job_id"),
            DevopsJenkinsBuild.build_number == data["build_number"],
        )
        .first()
    )
    if build:
        for field, value in data.items():
            setattr(build, field, value)
    else:
        build = DevopsJenkinsBuild(**data)
        db.add(build)
    db.commit()
    db.refresh(build)
    return build


def ingest_jenkins_webhook(db: Session, payload: dict[str, Any]) -> DevopsJenkinsBuild:
    job_name = (
        payload.get("job_name")
        or payload.get("name")
        or payload.get("job", {}).get("name")
        or payload.get("full_project_name")
        or "Jenkins Job"
    )
    build_number = str(
        payload.get("build_number")
        or payload.get("number")
        or payload.get("build", {}).get("number")
        or payload.get("build", {}).get("full_url")
        or datetime.now().timestamp()
    )
    if _bound_job_name(db, job_name):
        raise HTTPException(409, "已关联的 Job 通过 Jenkins 接口同步构建记录")
    job = _find_jenkins_job_by_name(db, job_name)
    if not job or not job.enabled:
        raise HTTPException(404, "未找到已启用的历史 Jenkins Job")
    status_value = payload.get("status") or payload.get("result") or payload.get("build", {}).get("status") or "running"
    commit_sha = (
        payload.get("commit_sha")
        or payload.get("sha")
        or payload.get("git_commit")
        or payload.get("build", {}).get("commit_sha")
    )
    return create_jenkins_build(
        db,
        DevopsJenkinsBuildCreate(
            job_id=job.id,
            job_name=job_name,
            build_number=build_number,
            build_url=payload.get("build_url") or payload.get("url") or payload.get("build", {}).get("full_url"),
            branch_name=payload.get("branch_name") or payload.get("branch") or payload.get("git_branch"),
            commit_sha=commit_sha,
            status=str(status_value).lower(),
            trigger_user=payload.get("trigger_user") or payload.get("user_name") or payload.get("user"),
            duration_seconds=_duration_seconds(payload),
            started_at=_parse_datetime(payload.get("started_at") or payload.get("timestamp")),
            finished_at=_parse_datetime(payload.get("finished_at")),
            raw_payload=payload,
        ),
    )


def _bound_job_name(db: Session, name: str) -> bool:
    return (db.query(DevopsJenkinsJob.id)
            .join(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
            .filter(DevopsJenkinsJob.job_name == name, DevopsJenkinsJob.deleted == 0).first()) is not None


def delete_jenkins_job(db: Session, job_id: int) -> None:
    from app.services.delivery_service import guard_job
    guard_job(db, job_id)
    job = _get_jenkins_job(db, job_id)
    binding = db.query(JenkinsBinding).filter_by(job_id=job_id).one_or_none()
    if binding:
        binding.webhook_token_encrypted = None
    job.deleted = 1
    job.delete_time = datetime.now()
    db.commit()


def list_commits(db: Session, actor: User, object_type: str | None = None,
                 object_id: int | None = None) -> list[dict[str, Any]]:
    query = db.query(DevopsCommit).options(
        defer(DevopsCommit.diff_text), defer(DevopsCommit.diff_json), defer(DevopsCommit.raw_payload)
    ).filter(DevopsCommit.deleted == 0)
    if object_type and object_id:
        query = query.join(DevopsCommitLink, DevopsCommitLink.commit_id == DevopsCommit.id).filter(
            DevopsCommit.is_merge_only.is_(False),
            DevopsCommitLink.object_type == object_type,
            DevopsCommitLink.object_id == object_id,
        )
    query = scope_repositories(db, query, DevopsCommit.repository_id, actor)
    commits = query.order_by(DevopsCommit.committed_at.desc(), DevopsCommit.id.desc()).all()
    return _commit_summaries(db, commits, actor)


def _commit_summaries(db: Session, commits: list[DevopsCommit], actor: User) -> list[dict[str, Any]]:
    if not commits:
        return []
    ids = [commit.id for commit in commits]
    review_ids = [commit.id for commit in commits if not commit.is_merge_only]
    links = defaultdict(dict)
    for link in db.query(DevopsCommitLink).filter(DevopsCommitLink.commit_id.in_(review_ids)).order_by(DevopsCommitLink.id):
        links[link.commit_id][(link.object_type, link.object_id)] = "unsubmitted"
    # A later push can be linked to an item without being part of its open round.
    targets = {key for refs in links.values() for key in refs}
    active = {
        (row.object_type, row.object_id): row.id
        for row in db.query(WorkItemReviewRound.object_type, WorkItemReviewRound.object_id, WorkItemReviewRound.id)
        .filter(WorkItemReviewRound.status == "open",
                tuple_(WorkItemReviewRound.object_type, WorkItemReviewRound.object_id).in_(targets))
    } if targets else {}
    reviews = reviews_for_commits(db, review_ids)
    builds = latest_build_statuses(db, actor, ids)
    projects = dict(db.query(RepositoryLink.repository_id, RepositoryLink.project_id)
                    .filter(RepositoryLink.repository_id.in_({c.repository_id for c in commits if c.repository_id})).all())
    diffs = {r.id for r in db.query(DevopsCommit.id).filter(
        DevopsCommit.id.in_(ids), (DevopsCommit.diff_text != "") | (func.json_length(DevopsCommit.diff_json) > 0)
        & (func.json_type(DevopsCommit.diff_json) != "NULL"))}
    summaries = []
    for commit in commits:
        summary = _commit_to_dict(commit)
        summary.update(committer_name=commit.committer_name, parent_shas=commit.parent_shas, merge_info=commit.merge_info)
        linked = links[commit.id]
        rounds = reviews.get(commit.id, {})
        for key, review in rounds.items():
            linked[key] = "pending" if review.status == "open" else review.status
        if commit.is_merge_only:
            summary["review_status"] = "not_required"
        elif rounds:
            # Historical rounds can predate synchronization of the commit fields.
            status_value, decision = review_result(list(rounds.values()))
            summary.update(
                review_status=status_value,
                reviewer_id=decision.decision_by_id if decision else None,
                review_time=decision.decision_at if decision else None,
                review_remark=decision.remark if decision else None,
            )
        elif commit.review_status == "pending":
            summary["review_status"] = "unsubmitted" if linked else "unlinked"
        summary["links"] = []
        for key, state in linked.items():
            ref = {"object_type": key[0], "object_id": key[1], "review_status": state}
            if state in {"unsubmitted", "rejected"} and key in active:
                ref["active_review_id"] = active[key]
            summary["links"].append(ref)
        summary["build_status"] = builds.get(commit.id)
        summary["project_id"] = projects.get(commit.repository_id)
        summary["has_diff"] = commit.id in diffs
        summaries.append(summary)
    return summaries


def get_commit_detail(db: Session, commit_id: int, actor: User) -> dict[str, Any]:
    commit = _get_commit(db, commit_id)
    link = find_link(db, commit.repository_id)
    if link:
        check_project(db, link.project_id, actor, writable=False)
    return {
        **_commit_summaries(db, [commit], actor)[0],
        "diff_text": commit.diff_text,
        "diff_json": commit.diff_json,
    }


def ingest_commit(db: Session, payload: DevopsCommitIngest, *, push_jobs: set[int] | None = None,
                  binding: RepositoryLink | None = None, persist=True, merge_only=False, push_metadata=None) -> DevopsCommit:
    data = payload.model_dump()
    binding = binding or find_link(db, payload.repository_id)
    if binding:
        if not binding.enabled or payload.provider != db.get(DevopsRepository, binding.repository_id).provider:
            raise HTTPException(409, "接入已停用或仓库平台不匹配")
        check_project(db, binding.project_id)
        data["external_project_id"] = str(binding.remote_id)
    data["short_sha"] = data.get("short_sha") or data["commit_sha"][:8]
    data["title"] = data.get("title") or _first_line(data.get("message")) or data["short_sha"]
    commit = (
        db.query(DevopsCommit)
        .filter(
            DevopsCommit.provider == data["provider"],
            DevopsCommit.repository_id == data.get("repository_id"),
            DevopsCommit.commit_sha == data["commit_sha"],
        )
        .first()
    )
    if commit:
        if commit.deleted:
            # Replayed webhooks must not recreate work item reviews for cleared history.
            return commit
        if binding and commit.branch_name:
            data.pop("branch_name", None)
        for field, value in data.items():
            if value is None or (field in {"diff_text", "diff_json"} and not value):
                continue
            setattr(commit, field, value)
    else:
        commit = DevopsCommit(**data)
        db.add(commit)
        db.flush()

    # Only verified remote metadata can set this flag. A later push or manual
    # re-import cannot undo it or turn an existing review snapshot into a new one.
    if merge_only:
        commit.is_merge_only = True
    if push_metadata is not None and not binding:
        apply_git_metadata(commit, push_metadata)
    if not commit.is_merge_only:
        links = resolve_commit_references(db, f"{commit.title or ''}\n{commit.message or ''}",
                                          project_id=binding.project_id if binding else None)
        for link in links:
            _ensure_commit_link(db, commit.id, link["object_type"], link["object_id"])
        if not binding:
            _ensure_review_task(db, commit, links)
            trigger_linked_work_item_reviews(db, commit, links)
    if push_jobs:
        enqueue_automatic(db, commit, "push", push_jobs=push_jobs)
    if persist:
        db.commit()
        db.refresh(commit)
    else:
        db.flush()
    return commit


def ingest_gitlab_webhook(db: Session, payload: dict[str, Any], *, webhook_token=None, admin=False) -> list[DevopsCommit]:
    """Legacy unbound Jenkins hooks. Linked repositories have their own authenticated endpoint."""
    project = payload.get("project") or {}
    repository = payload.get("repository") or {}
    if not isinstance(project, dict) or not isinstance(repository, dict):
        raise HTTPException(422, "GitLab 项目格式无效")
    repo = _legacy_gitlab_repository(db, project, repository, admin)
    jobs = verified_push_jobs(db, repo.id, webhook_token) if repo else set()
    if not jobs and not admin:
        raise HTTPException(403, "请使用仓库专属回调或配置已登记的 Jenkins Webhook 密钥")
    if payload.get("object_kind", "push") != "push":
        return []
    return _ingest_push(db, payload, repo, jobs)


def ingest_gitea_webhook(db: Session, payload: dict[str, Any], body: bytes, signature: str | None):
    remote_id = (payload.get("repository") or {}).get("id")
    repos = db.query(DevopsRepository).filter_by(
        provider="gitea", external_project_id=str(remote_id), enabled=1, deleted=0,
    ).all()
    matches = [(repo, verified_push_jobs(db, repo.id, signature, gitea_body=body)) for repo in repos]
    verified = [(repo, jobs) for repo, jobs in matches if jobs and not find_link(db, repo.id)]
    if len(verified) != 1:
        raise HTTPException(403, "Gitea 签名验证失败或无法唯一确定仓库")
    repo, jobs = verified[0]
    if not (payload.get("ref") or "").startswith("refs/heads/"):
        return []
    return _ingest_push(db, payload, repo, jobs)


def _ingest_push(db, payload, repo, jobs):
    commits = payload.get("commits") or []
    branch_name = _ref_to_branch(payload.get("ref"))
    result = []
    for item in commits:
        author = item.get("author") or {}
        result.append(
            ingest_commit(
                db,
                DevopsCommitIngest(
                    provider=repo.provider if repo else "gitlab",
                    repository_id=repo.id if repo else None,
                    external_project_id=repo.external_project_id if repo else None,
                    commit_sha=item.get("id") or item.get("sha"),
                    short_sha=(item.get("id") or item.get("sha") or "")[:8],
                    branch_name=branch_name,
                    title=item.get("title") or _first_line(item.get("message")),
                    message=item.get("message"),
                    author_name=author.get("name"),
                    author_email=author.get("email"),
                    committed_at=_parse_datetime(item.get("timestamp")),
                    web_url=item.get("url"),
                    diff_text=item.get("diff_text"),
                    diff_json=item.get("diffs") or item.get("diff_json"),
                    raw_payload=item,
                ),
                push_jobs=jobs if (payload.get("ref") or "").startswith("refs/heads/") else None,
                push_metadata=item,
            )
        )
    return [commit for commit in result if not commit.deleted]


def resolve_commit_references(db: Session, message: str, *, project_id=None) -> list[dict[str, int | str]]:
    found: list[dict[str, int | str]] = []
    seen = set()
    for object_type, pattern in REFERENCE_PATTERNS:
        for match in pattern.finditer(message or ""):
            object_id = int(match.group(1))
            key = (object_type, object_id)
            if key in seen or not _object_exists(db, object_type, object_id, project_id):
                continue
            seen.add(key)
            found.append({"object_type": object_type, "object_id": object_id})
    return found


def list_review_tasks(db: Session, status_value: str | None = None, actor=None) -> list[dict[str, Any]]:
    query = (
        db.query(DevopsCodeReviewTask)
        .join(DevopsCommit, DevopsCommit.id == DevopsCodeReviewTask.commit_id)
        .filter(DevopsCommit.deleted == 0, DevopsCommit.is_merge_only.is_(False))
        .order_by(DevopsCodeReviewTask.id.desc())
    )
    if status_value:
        query = query.filter(DevopsCodeReviewTask.status == status_value)
    tasks = scope_repositories(db, query, DevopsCommit.repository_id, actor).all()
    commit_ids = [item.commit_id for item in tasks]
    commits = {
        item.id: item
        for item in db.query(DevopsCommit).filter(DevopsCommit.id.in_(commit_ids)).all()
    } if commit_ids else {}
    return [
        {
            "id": task.id,
            "commit_id": task.commit_id,
            "title": task.title,
            "owner_id": task.owner_id,
            "status": task.status,
            "create_time": task.create_time,
            "finish_time": task.finish_time,
            "commit": _commit_to_dict(commits[task.commit_id]) if task.commit_id in commits else None,
            "links": _commit_links(db, task.commit_id),
        }
        for task in tasks
    ]


def mark_commit_reviewed(db: Session, commit_id: int, payload: DevopsReviewRequest) -> DevopsCommit:
    commit = _get_commit(db, commit_id)
    if commit.is_merge_only:
        raise HTTPException(409, "合并提交无需重复评审")
    if _commit_links(db, commit.id) or reviews_for_commits(db, [commit.id]):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="关联工作项的提交请在代码评审中处理")
    commit.review_status = "reviewed"
    commit.reviewer_id = payload.reviewer_id
    commit.review_time = datetime.now()
    commit.review_remark = payload.remark
    task = db.query(DevopsCodeReviewTask).filter(DevopsCodeReviewTask.commit_id == commit.id).first()
    if task:
        task.status = "reviewed"
        task.finish_time = commit.review_time
    db.commit()
    db.refresh(commit)
    return commit


def _get_repository(db: Session, repository_id: int) -> DevopsRepository:
    repo = db.query(DevopsRepository).filter(DevopsRepository.id == repository_id, DevopsRepository.deleted == 0).first()
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")
    return repo


def _get_jenkins_job(db: Session, job_id: int) -> DevopsJenkinsJob:
    job = db.query(DevopsJenkinsJob).filter(DevopsJenkinsJob.id == job_id, DevopsJenkinsJob.deleted == 0).first()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jenkins job not found")
    return job


def _find_jenkins_job_by_name(db: Session, job_name: str) -> DevopsJenkinsJob | None:
    return (
        db.query(DevopsJenkinsJob)
        .filter(DevopsJenkinsJob.job_name == job_name, DevopsJenkinsJob.deleted == 0)
        .first()
    )


def _commit_id_for_sha(db: Session, commit_sha: str | None) -> int | None:
    if not commit_sha:
        return None
    commit = (
        db.query(DevopsCommit)
        .outerjoin(RepositoryLink, RepositoryLink.repository_id == DevopsCommit.repository_id)
        .filter(DevopsCommit.commit_sha == commit_sha, DevopsCommit.deleted == 0, RepositoryLink.id.is_(None))
        .first()
    )
    return commit.id if commit else None


def _duration_seconds(payload: dict[str, Any]) -> int | None:
    value = payload.get("duration_seconds") or payload.get("duration")
    if value is None and isinstance(payload.get("build"), dict):
        value = payload["build"].get("duration")
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number // 1000 if number > 100000 else number


def _get_commit(db: Session, commit_id: int) -> DevopsCommit:
    commit = db.query(DevopsCommit).filter(DevopsCommit.id == commit_id, DevopsCommit.deleted == 0).first()
    if not commit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Commit not found")
    return commit


def _ensure_commit_link(db: Session, commit_id: int, object_type: str, object_id: int) -> None:
    exists = db.query(DevopsCommitLink).filter(
        DevopsCommitLink.commit_id == commit_id,
        DevopsCommitLink.object_type == object_type,
        DevopsCommitLink.object_id == object_id,
    ).first()
    if not exists:
        db.add(DevopsCommitLink(commit_id=commit_id, object_type=object_type, object_id=object_id))


def _ensure_review_task(db: Session, commit: DevopsCommit, links: list[dict[str, Any]]) -> None:
    task = db.query(DevopsCodeReviewTask).filter(DevopsCodeReviewTask.commit_id == commit.id).first()
    author_id = _commit_author_user_id(db, commit)
    owner_id = _project_reviewer_user_id(db, links, author_id) or _first_owner_id(db, links, author_id) or _fallback_reviewer_user_id(db, author_id)
    if task:
        task.title = f"Code Review: {commit.short_sha or commit.commit_sha[:8]} {commit.title or ''}".strip()
        if not task.owner_id:
            task.owner_id = owner_id
        return
    db.add(
        DevopsCodeReviewTask(
            commit_id=commit.id,
            title=f"Code Review: {commit.short_sha or commit.commit_sha[:8]} {commit.title or ''}".strip(),
            owner_id=owner_id,
        )
    )


def _first_owner_id(db: Session, links: list[dict[str, Any]], exclude_user_id: int | None = None) -> int | None:
    for link in links:
        model = {"requirement": Requirement, "task": Task, "bug": Bug}.get(str(link["object_type"]))
        if not model:
            continue
        item = db.query(model).filter(model.id == link["object_id"]).first()
        owner_id = getattr(item, "owner_id", None) if item else None
        if owner_id and owner_id != exclude_user_id:
            return owner_id
    return None


def _project_reviewer_user_id(db: Session, links: list[dict[str, Any]], exclude_user_id: int | None = None) -> int | None:
    for project_id in _linked_project_ids(db, links):
        owner_id = default_tech_lead_id(db, project_id, exclude_user_id=exclude_user_id)
        if owner_id:
            return owner_id
    return None


def _linked_project_ids(db: Session, links: list[dict[str, Any]]) -> list[int]:
    result: list[int] = []
    seen = set()
    for link in links:
        model = {"requirement": Requirement, "task": Task, "bug": Bug}.get(str(link["object_type"]))
        if not model:
            continue
        item = db.query(model).filter(model.id == link["object_id"]).first()
        project_id = getattr(item, "project_id", None) if item else None
        if project_id and project_id not in seen:
            result.append(project_id)
            seen.add(project_id)
    return result


def _commit_author_user_id(db: Session, commit: DevopsCommit) -> int | None:
    if commit.author_email:
        user = (
            db.query(User)
            .filter(User.deleted == 0, User.is_active.is_(True), User.email == commit.author_email)
            .first()
        )
        if user:
            return user.id
    if commit.author_name:
        user = (
            db.query(User)
            .filter(
                User.deleted == 0,
                User.is_active.is_(True),
                (User.full_name == commit.author_name) | (User.username == commit.author_name),
            )
            .first()
        )
        if user:
            return user.id
    return None


def _fallback_reviewer_user_id(db: Session, exclude_user_id: int | None = None) -> int | None:
    row = (
        db.query(User.id)
        .filter(
            User.deleted == 0,
            User.is_active.is_(True),
            User.is_system_admin.is_(True),
        )
        .order_by(User.id.asc())
    )
    if exclude_user_id:
        row = row.filter(User.id != exclude_user_id)
    row = row.first()
    return row.id if row else None


def _object_exists(db: Session, object_type: str, object_id: int, project_id=None) -> bool:
    model = {"requirement": Requirement, "task": Task, "bug": Bug}.get(object_type)
    if not model:
        return False
    query = db.query(model.id).filter(model.id == object_id, model.deleted == 0)
    if project_id is not None:
        query = query.filter(model.project_id == project_id)
    return query.first() is not None


def _commit_links(db: Session, commit_id: int) -> list[dict[str, Any]]:
    return [
        {"object_type": item.object_type, "object_id": item.object_id}
        for item in db.query(DevopsCommitLink).filter(DevopsCommitLink.commit_id == commit_id).all()
    ]


def _commit_to_dict(commit: DevopsCommit) -> dict[str, Any]:
    return {
        "id": commit.id,
        "provider": commit.provider,
        "repository_id": commit.repository_id,
        "external_project_id": commit.external_project_id,
        "commit_sha": commit.commit_sha,
        "short_sha": commit.short_sha,
        "branch_name": commit.branch_name,
        "title": commit.title,
        "message": commit.message,
        "author_name": commit.author_name,
        "author_email": commit.author_email,
        "committed_at": commit.committed_at,
        "web_url": commit.web_url,
        "review_status": commit.review_status,
        "reviewer_id": commit.reviewer_id,
        "review_time": commit.review_time,
        "review_remark": commit.review_remark,
        "create_time": commit.create_time,
    }


def _legacy_gitlab_repository(db, project, repository, admin):
    project_id = project.get("id")
    if project_id is None:
        return None
    repos = (
        db.query(DevopsRepository)
        .filter(DevopsRepository.provider == "gitlab", DevopsRepository.external_project_id == str(project_id), DevopsRepository.deleted == 0)
        .with_for_update().all()
    )
    if repos:
        url = project.get("web_url") or repository.get("homepage")
        candidates = [r for r in repos if not url or not r.repository_url or
                      r.repository_url.rstrip("/").removesuffix(".git") == url]
        if len(candidates) != 1 or not candidates[0].enabled or find_link(db, candidates[0].id):
            raise HTTPException(403, "请使用仓库管理中该仓库专属的 Webhook 地址")
        return candidates[0]
    if not admin:
        raise HTTPException(403, "GitLab 仓库尚未登记")
    repo = DevopsRepository(
        provider="gitlab",
        name=project.get("name") or repository.get("name") or f"GitLab {project_id}",
        repository_url=project.get("web_url") or repository.get("homepage"),
        external_project_id=str(project_id),
        default_branch=project.get("default_branch"),
    )
    db.add(repo)
    db.flush()
    return repo


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _ref_to_branch(ref: str | None) -> str | None:
    return ref.removeprefix("refs/heads/") if ref else None


def _first_line(value: str | None) -> str | None:
    return (value or "").strip().splitlines()[0] if (value or "").strip() else None
