"""Register a verified Git repository and ingest authenticated events independently of Jenkins."""
from datetime import datetime
import secrets

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from app.views.repository_view import LinkCreate, RemoteRepositoryCreate

from app.core.security import SecretConfigurationError, decrypt_integration_secret, encrypt_integration_secret
from app.models.devops import DevopsCommit, DevopsCommitLink, DevopsGitPlatformConnection, DevopsJenkinsJob, DevopsRepository
from app.models.devops_integration import ChangeRequest, DeliveryAction, RepositoryLink, RepositoryPipeline
from app.models.jenkins import JenkinsBinding
from app.models.project import Project
from app.models.workflow_definition import WorkflowState
from app.services import devops_service, work_item_review_service
from app.models.user import User
from app.services.git_account_service import personal_client
from app.services.git_client import check_branch, check_sha, platform_client, validated_root
from app.services.gitea_merge import apply_history, history_records, verified_merge_only
from app.services.project_permission_service import can_manage_project, visible_project_ids
from app.services.repository_access import check_project, find_link, record, remote_for, require_link
from app.services.review_commit_service import attach_commits, project_review_commits, reviews_for_commits, round_commit_ids
from app.views.devops_view import DevopsCommitIngest


def _encrypt(secret):
    value = secrets.token_hex(32) if secret is None else secret.get_secret_value().strip()
    if len(value) < 8:
        raise HTTPException(422, "Webhook 密钥至少 8 个字符")
    try:
        return encrypt_integration_secret(value)
    except SecretConfigurationError:
        raise HTTPException(503, "请先配置平台集成密钥") from None


def _secret(link):
    try:
        return decrypt_integration_secret(link.secret_encrypted)
    except (InvalidToken, SecretConfigurationError):
        raise HTTPException(409, "无法读取 Webhook 密钥，请重新配置") from None


def merge_policy(link):
    return {key: getattr(link, key) for key in ("require_work_item", "require_code_review", "require_build")}


def set_merge_policy(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True, lock=True)
    if data.require_code_review and not data.require_work_item:
        raise HTTPException(422, "代码评审需要同时启用工作项关联检查")
    if data.require_build and not link.require_build:
        pipeline = db.query(RepositoryPipeline).filter_by(repository_id=rid, enabled=True).first()
        if not pipeline or not pipeline.verify_job_id:
            raise HTTPException(409, "请先在 Jenkins 中配置并启用此仓库的验证流水线")
    before = merge_policy(link)
    after = data.model_dump()
    for key, value in after.items():
        setattr(link, key, value)
    record(db, link.project_id, rid, actor, "repository.merge_policy", before=before, after=after)
    db.commit()
    return after


def describe(db, link, actor):
    project = db.get(Project, link.project_id)
    creator = db.get(User, link.created_by)
    action = db.query(DeliveryAction).filter_by(repository_id=link.repository_id, action="repository.link").first()
    details = action.details if action else {}
    return {
        "merge_policy": merge_policy(link),
        "provider": db.get(DevopsRepository, link.repository_id).provider,
        "created_by": link.created_by, "creator_name": creator.full_name if creator else None,
        "git_username": details.get("git_username"), "remote_created": details.get("remote_created", False),
        "repository_id": link.repository_id, "project_id": link.project_id, "project_name": project.name,
        "connection_id": link.connection_id, "remote_id": link.remote_id, "full_name": link.full_name,
        "enabled": link.enabled, "installed": bool(link.hook_id), "last_event_at": link.last_event_at,
        "last_sync_at": link.last_sync_at, "can_manage": can_manage_project(db, link.project_id, actor),
        "webhook_path": f"/api/v1/devops/repositories/{link.repository_id}/webhook",
        "callback_base_url": link.callback_base_url,
    }


def list_links(db, actor, project_id=None):
    query = db.query(RepositoryLink).filter(RepositoryLink.project_id.in_(visible_project_ids(db, actor)))
    if project_id is not None:
        query = query.filter(RepositoryLink.project_id == project_id)
    return [describe(db, row, actor) for row in query.order_by(RepositoryLink.id.desc())]


def create_link(db, actor, data):
    check_project(db, data.project_id, actor, manage=True)
    callback = validated_root(data.install_hook.base_url) if data.install_hook else None
    connection = db.query(DevopsGitPlatformConnection).filter_by(id=data.connection_id).with_for_update().first()
    if not actor.is_system_admin and (data.install_hook or data.webhook_secret or getattr(data, "repository_id", None)):
        raise HTTPException(403, "由系统管理员配置 Webhook 或接入已登记的仓库")
    client = personal_client(db, actor, data.connection_id)
    encrypted = _encrypt(data.webhook_secret)
    if isinstance(data, RemoteRepositoryCreate):
        remote = client.create_repository(data)
        link_data = LinkCreate(project_id=data.project_id, connection_id=data.connection_id,
                               remote_id=remote["id"], install_hook=data.install_hook)
        try:
            return _bind_remote(db, actor, connection, link_data, remote, callback, encrypted, client.username, True)
        except (HTTPException, SQLAlchemyError) as exc:
            db.rollback()
            raise HTTPException(409, f"远端仓库 {remote['full_name']} 已创建，请刷新关联列表，未关联时选择导入已有仓库") from exc
    remote = client.repository(data.remote_id)
    if client.provider in {"gitlab", "github"}:
        client.verify_code_access(remote["full_name"])
    return _bind_remote(db, actor, connection, data, remote, callback, encrypted, client.username, False)


def _bind_remote(db, actor, connection, data, remote, callback, encrypted, git_username, created):
    provider = connection.provider
    if len(remote["full_name"]) > 150 or len(remote["repository_url"]) > 1000 or len(remote["default_branch"]) > 128:
        raise HTTPException(422, "仓库完整路径超过 150 个字符、默认分支超过 128 个字符或地址过长")
    if remote["archived"]:
        raise HTTPException(409, "不能接入已归档仓库")
    if db.query(RepositoryLink.id).filter_by(connection_id=data.connection_id, remote_id=data.remote_id).first():
        raise HTTPException(409, "此远端仓库已有项目关联")
    if provider in {"gitlab", "github"}:
        # Background events use the platform credential, never an arbitrary member's OAuth token.
        try:
            service = platform_client(connection)
            service_repo = service.repository(data.remote_id)
            service.verify_code_access(service_repo["full_name"])
        except HTTPException as exc:
            if exc.status_code not in {403, 404}:
                raise
            raise HTTPException(409, "Git 平台服务账号无法访问该项目，请先授予其读取仓库权限") from None
        if service_repo["full_name"] != remote["full_name"]:
            raise HTTPException(409, "Git 仓库路径已变化，请刷新后重试")
    if data.repository_id:
        repo = db.query(DevopsRepository).filter_by(id=data.repository_id, deleted=0).with_for_update().first()
        if not repo or not repo.enabled:
            raise HTTPException(404, "请先登记并启用仓库")
        if repo.provider != provider or repo.external_project_id not in (None, "", str(data.remote_id)):
            raise HTTPException(409, "远端仓库与已有登记不匹配")
        if repo.repository_url and repo.repository_url.rstrip("/").removesuffix(".git") != remote["repository_url"]:
            raise HTTPException(409, "已登记的仓库地址与远端仓库不一致")
        if find_link(db, repo.id):
            raise HTTPException(409, "此仓库已接入")
        conflict = (db.query(JenkinsBinding.id).join(DevopsJenkinsJob, DevopsJenkinsJob.id == JenkinsBinding.job_id)
                    .filter(DevopsJenkinsJob.repository_id == repo.id, JenkinsBinding.project_id != data.project_id,
                            DevopsJenkinsJob.deleted == 0).first())
        if conflict:
            raise HTTPException(409, "此仓库已有其他项目的 Jenkins Job")
        linked = (db.query(DevopsCommitLink).join(DevopsCommit, DevopsCommitLink.commit_id == DevopsCommit.id)
                  .filter(DevopsCommit.repository_id == repo.id, DevopsCommit.deleted == 0))
        for ref in linked:
            if not devops_service._object_exists(db, ref.object_type, ref.object_id, data.project_id):
                raise HTTPException(409, "仓库已有其他项目的工作项记录，不能变更归属")
    else:
        if db.query(DevopsRepository.id).filter_by(provider=provider, repository_url=remote["repository_url"],
                                                   deleted=0).first():
            raise HTTPException(409, "仓库已登记，请在该仓库上选择关联项目")
        repo = DevopsRepository(name=remote["full_name"], provider=provider)
    repo.repository_url = remote["repository_url"]
    repo.external_project_id = str(remote["id"])
    repo.default_branch = remote["default_branch"]
    db.add(repo)
    db.flush()
    link = RepositoryLink(repository_id=repo.id, connection_id=data.connection_id, project_id=data.project_id,
                          remote_id=data.remote_id, full_name=remote["full_name"], created_by=actor.id,
                          secret_encrypted=encrypted, callback_base_url=callback)
    db.add(link)
    record(db, link.project_id, repo.id, actor, "repository.link", remote_id=link.remote_id,
           git_username=git_username, remote_created=created)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "该仓库已经接入") from None
    # Commit the binding first so a failed installation can reuse the same encrypted key.
    if data.install_hook:
        try:
            return install_hook(db, link.repository_id, actor, data.install_hook)
        except HTTPException as exc:
            db.rollback()
            return {**describe(db, link, actor), "installation_error": exc.detail}
    return describe(db, link, actor)


def update_link(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True, active=False, lock=True)
    if data.enabled is not None:
        link.enabled = data.enabled
    if data.webhook_secret:
        if not actor.is_system_admin:
            raise HTTPException(403, "只有系统管理员可以更换 Webhook 密钥")
        link.secret_encrypted = _encrypt(data.webhook_secret)
        link.hook_id = None
    record(db, link.project_id, rid, actor, "repository.configure", enabled=link.enabled,
           secret_changed=bool(data.webhook_secret))
    db.commit()
    return describe(db, link, actor)


def install_hook(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True, lock=True)
    base = validated_root(data.base_url)
    if link.hook_id:
        if base != link.callback_base_url:
            raise HTTPException(409, "已有回调，请在 Git 平台管理原 Webhook")
        return describe(db, link, actor)
    link.callback_base_url = base
    url = base + describe(db, link, actor)["webhook_path"]
    link.hook_id = remote_for(db, link, actor=actor).install_hook(link.full_name, link.hook_id, url, _secret(link))
    record(db, link.project_id, rid, actor, "repository.install_hook", hook=link.hook_id)
    db.commit()
    return describe(db, link, actor)


def save_commit(db, client, link, item, branch, *, jobs=None, extra_message="", pull=None):
    sha = check_sha(item.get("sha") or item.get("id"))
    info = item.get("commit") or item
    author = info.get("author") or {}
    message = str(info.get("message") or "")
    prior = db.query(DevopsCommit).filter_by(repository_id=link.repository_id, provider=client.provider, commit_sha=sha).first()
    if prior and prior.deleted:
        return None
    metadata, pull = history_records(client, link, item, pull=pull, prior=prior)
    merge_only = (prior and prior.is_merge_only) or verified_merge_only(client, link, metadata, pull=pull)
    diff = None
    if not prior or not prior.diff_text:
        try:
            diff = client.diff(link.full_name, sha)
        except HTTPException:
            # A temporary diff failure must not lose the push or its references.
            pass
    row = devops_service.ingest_commit(db, DevopsCommitIngest(
        provider=client.provider, repository_id=link.repository_id, commit_sha=sha, branch_name=branch,
        message=message, title=(devops_service._first_line(message) or sha[:8])[:500],
        author_name=(author.get("name") or "")[:150], author_email=(author.get("email") or "")[:255],
        committed_at=devops_service._parse_datetime(author.get("date") or item.get("timestamp")),
        diff_text=diff, web_url=client.commit_url(link.full_name, sha),
    ), binding=link, push_jobs=jobs, persist=False, merge_only=merge_only)
    apply_history(row, link, metadata, pull)
    if row.is_merge_only:
        db.flush()
        return row
    # A sync can traverse another branch's history. Only infer links on first registration.
    reference_text = extra_message if prior else branch + "\n" + extra_message
    for ref in devops_service.resolve_commit_references(db, reference_text, project_id=link.project_id):
        devops_service._ensure_commit_link(db, row.id, ref["object_type"], ref["object_id"])
    db.flush()
    return row


def sync_commits(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True, lock=True)
    client = remote_for(db, link)
    branch = check_branch(data.branch)
    items = client.commits(link.full_name, branch, data.page, data.limit)
    if not isinstance(items, list):
        raise HTTPException(502, "Git 平台未返回提交列表")
    count = sum(save_commit(db, client, link, row, branch) is not None for row in reversed(items[:data.limit]))
    link.last_sync_at = datetime.now()
    record(db, link.project_id, rid, actor, "repository.sync", branch=branch, count=count)
    db.commit()
    return {"count": count}


def github_actions_runs(db, rid, actor, head_sha, page):
    link = require_link(db, rid, actor)
    if db.get(DevopsRepository, rid).provider != "github":
        raise HTTPException(422, "此仓库未接入 GitHub")
    sha = check_sha(head_sha)
    if not db.query(DevopsCommit.id).filter_by(repository_id=rid, provider="github", commit_sha=sha, deleted=0).first():
        raise HTTPException(404, "请先同步此 GitHub 仓库的提交")
    return remote_for(db, link).workflow_runs(link.full_name, sha, page)


def fetch_diff(db, actor, commit_id):
    commit = devops_service._get_commit(db, commit_id)
    link = require_link(db, commit.repository_id, actor)
    commit.diff_text = remote_for(db, link).diff(link.full_name, commit.commit_sha)
    db.commit()
    return {"has_diff": bool(commit.diff_text)}


def commit_link_options(db, actor, commit_id, kind, keyword, page, page_size):
    # Keep the commit's diff and the work items' descriptions out of the picker.
    commit = db.query(DevopsCommit.repository_id, DevopsCommit.is_merge_only).filter_by(id=commit_id, deleted=0).one_or_none()
    if commit is None:
        raise HTTPException(404, "Commit not found")
    link = require_link(db, commit.repository_id, actor, manage=True)
    if commit.is_merge_only:
        raise HTTPException(409, "合并提交通过合并请求追溯工作项，无需直接关联")
    model = work_item_review_service.MODEL_BY_TYPE[kind]
    query = db.query(model.id, model.title).filter_by(project_id=link.project_id, deleted=0)
    term = keyword.strip()
    if term:
        pattern = dict(devops_service.REFERENCE_PATTERNS)[kind]
        match = pattern.fullmatch(term)
        number = match.group(1) if match else term.removeprefix("#")
        title_match = model.title.contains(term, autoescape=True)
        if number.isdecimal() and int(number) <= 2**63 - 1:
            exact_id = model.id == int(number)
            query = query.filter(or_(exact_id, title_match)).order_by(exact_id.desc())
        else:
            query = query.filter(title_match)
    total = query.order_by(None).count()
    rows = (query.outerjoin(WorkflowState, WorkflowState.id == model.current_state_id)
            .add_columns(WorkflowState.status_name).order_by(model.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    return {"items": [dict(row._mapping) for row in rows], "total": total, "page": page, "page_size": page_size}


def pull_links(db, ids):
    pairs = (db.query(DevopsCommitLink.object_type, DevopsCommitLink.object_id)
             .join(DevopsCommit, DevopsCommit.id == DevopsCommitLink.commit_id)
             .filter(DevopsCommit.id.in_(ids), DevopsCommit.is_merge_only.is_(False), DevopsCommit.deleted == 0)
             .distinct().order_by(DevopsCommitLink.object_type, DevopsCommitLink.object_id))
    return [{"object_type": kind, "object_id": item_id} for kind, item_id in pairs]


def edit_reference(db, actor, commit_id, kind, item_id, *, remove=False):
    commit = devops_service._get_commit(db, commit_id)
    link = require_link(db, commit.repository_id, actor, manage=True, lock=True)
    if commit.is_merge_only:
        raise HTTPException(409, "合并提交通过合并请求追溯工作项，无需直接关联")
    if not devops_service._object_exists(db, kind, item_id, link.project_id):
        raise HTTPException(409, "工作项不存在或不属于此项目")
    ref = {"object_type": kind, "object_id": item_id}
    existing = db.query(DevopsCommitLink).filter_by(commit_id=commit_id, **ref).one_or_none()
    if remove and existing:
        if (kind, item_id) in reviews_for_commits(db, [commit_id]).get(commit_id, {}):
            raise HTTPException(409, "已经进入评审的提交需保留关联历史")
        db.delete(existing)
        record(db, link.project_id, link.repository_id, actor, "commit.unlink", commit_id=commit_id, **ref)
    if not remove and not existing:
        db.add(DevopsCommitLink(commit_id=commit_id, **ref))
        record(db, link.project_id, link.repository_id, actor, "commit.link", commit_id=commit_id, **ref)
    db.flush()
    for pr in db.query(ChangeRequest).filter_by(repository_id=link.repository_id):
        if commit_id in pr.commit_ids:
            pr.links = pull_links(db, pr.commit_ids)
    db.commit()
    return {"linked": not remove}


def submit_commits(db, actor, kind, item_id, ids=None):
    # Serialize the workbench, Git and pull-request entry points on the same item.
    item = work_item_review_service._get_item(db, kind, item_id)
    if not item:
        raise HTTPException(404, "工作项不存在")
    check_project(db, item.project_id, actor)
    active = work_item_review_service._active_round(db, kind, item_id)
    if active:
        mine = db.query(DeliveryAction.id).filter(
            DeliveryAction.project_id == item.project_id, DeliveryAction.actor_id == actor.id,
            DeliveryAction.action == "review.submit", DeliveryAction.details["review_id"].as_integer() == active.id,
        ).first()
        if not mine and not can_manage_project(db, item.project_id, actor):
            raise HTTPException(403, "当前工作项已提交评审")
        if ids is None or set(ids).issubset(round_commit_ids(db, active)):
            return active
        raise HTTPException(409, "该工作项正在评审，所选提交未包含在本轮中，请在本轮结束后提审")

    # No body is the original workbench command. Only Git and PR selections specify an exact scope.
    commits = project_review_commits(db, item.project_id, kind, item_id, ids=ids)
    if ids is not None and (not ids or len(set(ids)) != len(commits)):
        raise HTTPException(409, "只能提交当前项目中已关联此工作项的有效提交")
    if ids is None and len(commits) > 100:
        raise HTTPException(422, "本轮最多可评审 100 条提交，请选择需要评审的提交")

    review = work_item_review_service.submit_work_item_review(db, kind, item_id, actor)
    attach_commits(db, review, list(commits))
    repositories = set(commits.values())
    record(db, item.project_id, next(iter(repositories)) if len(repositories) == 1 else None, actor,
           "review.submit", review_id=review.id, commit_ids=list(commits))
    return review
