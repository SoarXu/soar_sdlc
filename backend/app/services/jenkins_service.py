"""Jenkins instances, verified job bindings and project-scoped build history."""

from datetime import datetime
from fnmatch import fnmatchcase
import hmac
import logging
import re
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import SecretConfigurationError, decrypt_integration_secret, encrypt_integration_secret
from app.db.session import SessionLocal
from app.models.devops import DevopsCommit, DevopsJenkinsBuild, DevopsJenkinsJob, DevopsRepository
from app.models.delivery import DeliveryEnvironment
from app.models.devops_integration import RepositoryPipeline
from app.services import delivery_service
from app.models.jenkins import JenkinsBinding, JenkinsConnection, JenkinsRun
from app.models.project import Project
from app.models.user import User
from app.services.jenkins_client import JenkinsClient, job_parameters, job_path, normalize_url
from app.services.project_permission_service import visible_project_ids
from app.services.repository_access import find_link
from app.services.workflow_state_query_service import is_terminal_state
from app.views.devops_view import DevopsJenkinsBuildRead, DevopsJenkinsJobRead
from app.views.jenkins_view import JenkinsConnectionCreate, JenkinsConnectionUpdate, JenkinsJobLink, JenkinsJobSettings, JenkinsRunRead


logger = logging.getLogger(__name__)


def list_connections(db: Session, actor: User) -> dict:
    items = db.query(JenkinsConnection).order_by(JenkinsConnection.id.desc()).all() if actor.is_system_admin else []
    return {"can_manage": actor.is_system_admin, "items": items}


def get_connection(db: Session, cid: int, *, verified=False) -> JenkinsConnection:
    row = db.get(JenkinsConnection, cid)
    if not row:
        raise HTTPException(404, "未找到 Jenkins 连接")
    if verified and (not row.enabled or row.connection_status != "connected"):
        raise HTTPException(409, "请先启用并验证 Jenkins 连接")
    return row


def save_connection(db: Session, payload: JenkinsConnectionCreate | JenkinsConnectionUpdate, cid=None):
    row = get_connection(db, cid) if cid else JenkinsConnection()
    address = normalize_url(payload.base_url) if payload.base_url else row.base_url
    changed = address != row.base_url or (payload.username and payload.username != row.username)
    if changed and not payload.api_token:
        raise HTTPException(422, "修改服务地址或用户名后请重新输入 API Token")
    if cid and address != row.base_url and _bound_jobs(db, cid).first():
        raise HTTPException(409, "请先解除当前连接的 Job 关联，再更换 Jenkins 地址")
    if payload.api_token:
        value = payload.api_token.get_secret_value().strip()
        if not value:
            raise HTTPException(422, "请填写 Jenkins API Token")
        try:
            row.api_token_encrypted = encrypt_integration_secret(value)
        except SecretConfigurationError:
            raise HTTPException(503, "请先配置平台集成密钥 INTEGRATION_ENCRYPTION_KEY") from None
    if changed or payload.api_token or payload.enabled is False:
        row.connection_status = "pending"
        row.last_verified_at = row.version = row.last_error = None
    row.name = payload.name or row.name
    row.base_url = address
    row.username = payload.username or row.username
    if payload.enabled is not None:
        row.enabled = int(payload.enabled)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Jenkins 连接名称已存在") from None
    db.refresh(row)
    return row


def verify_connection(db: Session, cid: int):
    row = db.query(JenkinsConnection).filter_by(id=cid).with_for_update().first()
    if not row:
        raise HTTPException(404, "未找到 Jenkins 连接")
    if not row.enabled:
        raise HTTPException(409, "请先启用该连接")
    try:
        row.version = JenkinsClient(row).verify()
        row.connection_status = "connected"
        row.last_error = None
    except HTTPException as exc:
        row.version = None
        row.connection_status = "failed"
        row.last_error = exc.detail
    row.last_verified_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row


def _bound_jobs(db: Session, cid: int):
    return (db.query(DevopsJenkinsJob)
            .join(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
            .filter(DevopsJenkinsJob.deleted == 0, JenkinsBinding.connection_id == cid))


def delete_connection(db: Session, cid: int):
    row = get_connection(db, cid)
    if _bound_jobs(db, cid).first():
        raise HTTPException(409, "该连接仍有关联 Job，请先解除关联")
    db.delete(row)
    db.commit()


def _scope(db: Session, project_id: int, repository_id: int):
    project = db.get(Project, project_id)
    repo = db.get(DevopsRepository, repository_id)
    if not project or project.deleted:
        raise HTTPException(404, "未找到关联项目")
    if not repo or repo.deleted:
        raise HTTPException(404, "未找到关联仓库")
    if is_terminal_state(project) or not repo.enabled:
        raise HTTPException(409, "项目已结束或仓库已停用")
    link = find_link(db, repo.id)
    if link and (project_id != link.project_id or not link.enabled):
        raise HTTPException(409, "仓库未启用或归属其他项目")
    return repo


def _managed_job(db: Session, job_id: int, *, active=True):
    job = db.get(DevopsJenkinsJob, job_id)
    if not job or job.deleted:
        raise HTTPException(404, "未找到 Jenkins Job")
    binding = db.query(JenkinsBinding).filter_by(job_id=job_id).one_or_none()
    if not binding:
        raise HTTPException(409, "请先通过已验证的连接关联此 Job")
    if active and not job.enabled:
        raise HTTPException(409, "该 Job 已停用")
    _scope(db, binding.project_id, job.repository_id)
    return job, binding, get_connection(db, binding.connection_id, verified=True)


def _apply_settings(db, job, binding, payload, metadata, repo):
    if payload.trigger_mode != "manual" and "COMMIT_SHA" not in job_parameters(metadata):
        raise HTTPException(422, "自动构建需要 Jenkins Job 定义字符串参数 COMMIT_SHA，用于检出指定提交")
    if payload.trigger_mode == "push" or (payload.trigger_mode == "approved" and payload.webhook_token):
        linked = find_link(db, repo.id)
        if repo.provider == "github" and not linked:
            raise HTTPException(422, "请先在仓库管理中将 GitHub 仓库关联到项目，安装仓库专属 Webhook")
        if repo.provider not in {"gitea", "gitlab", "github"} or not (repo.external_project_id or "").strip():
            raise HTTPException(422, "请在仓库管理中配置 Git 平台的远端仓库 ID")
        if linked:
            binding.webhook_token_encrypted = None
        elif payload.webhook_token:
            try:
                binding.webhook_token_encrypted = encrypt_integration_secret(payload.webhook_token.get_secret_value())
            except SecretConfigurationError:
                raise HTTPException(503, "请先配置平台集成密钥") from None
        if not binding.webhook_token_encrypted and not linked:
            raise HTTPException(422, "请填写与 Git Webhook 一致的密钥")
    elif payload.trigger_mode == "manual":
        binding.webhook_token_encrypted = None
    job.enabled = int(payload.enabled)
    job.branch_pattern = payload.branch_pattern
    binding.trigger_mode = payload.trigger_mode


def bind_job(db: Session, data: JenkinsJobLink):
    # Serialize a connection's link operations, including two tabs linking the same Job.
    connection = db.query(JenkinsConnection).filter_by(id=data.connection_id).with_for_update().first()
    if not connection or not connection.enabled or connection.connection_status != "connected":
        raise HTTPException(409, "请先启用并验证 Jenkins 连接")
    repo = _scope(db, data.project_id, data.repository_id)
    if _bound_jobs(db, connection.id).filter(DevopsJenkinsJob.job_name == data.job_name).with_for_update().first():
        raise HTTPException(409, "该 Jenkins Job 已关联")
    path = job_path(data.job_name)
    reserved = (db.query(DeliveryEnvironment.id)
                .join(DevopsJenkinsJob, DeliveryEnvironment.job_id == DevopsJenkinsJob.id)
                .filter(DevopsJenkinsJob.jenkins_url == connection.base_url + path + "/").with_for_update().first())
    if reserved:
        raise HTTPException(409, "该 Jenkins Job 已用于环境部署，不能重复关联")
    if len(connection.base_url + path) >= 1000:
        raise HTTPException(422, "Jenkins Job 路径过长")
    metadata = JenkinsClient(connection).job(data.job_name)
    job = DevopsJenkinsJob(job_name=data.job_name, repository_id=data.repository_id,
                           jenkins_url=connection.base_url + path + "/")
    binding = JenkinsBinding(connection_id=connection.id, project_id=data.project_id)
    _apply_settings(db, job, binding, data, metadata, repo)
    db.add(job)
    db.flush()
    binding.job_id = job.id
    db.add(binding)
    db.commit()
    return _job_read(job, binding, connection)


def update_job(db: Session, job_id: int, data: JenkinsJobSettings):
    delivery_service.guard_job(db, job_id)
    job, binding, connection = _managed_job(db, job_id, active=False)
    metadata = JenkinsClient(connection).job(job.job_name, history=not data.enabled)
    _apply_settings(db, job, binding, data, metadata, db.get(DevopsRepository, job.repository_id))
    db.commit()
    return _job_read(job, binding, connection)


def _job_read(job, binding, connection, run=None):
    result = DevopsJenkinsJobRead.model_validate(job).model_dump()
    if binding:
        result.update(connection_id=binding.connection_id, project_id=binding.project_id,
                      connection_name=connection.name if connection else None, trigger_mode=binding.trigger_mode,
                      has_webhook_token=bool(binding.webhook_token_encrypted), last_synced_at=binding.last_synced_at,
                      last_error=binding.last_error, last_run=JenkinsRunRead.model_validate(run) if run else None)
    return result


def verified_push_jobs(db: Session, repo_id: int, signature: str | None, *, gitea_body: bytes | None = None):
    bindings = (db.query(JenkinsBinding, DevopsJenkinsJob.enabled)
                .join(DevopsJenkinsJob, JenkinsBinding.job_id == DevopsJenkinsJob.id)
                .filter(DevopsJenkinsJob.repository_id == repo_id, DevopsJenkinsJob.deleted == 0,
                        JenkinsBinding.webhook_token_encrypted.isnot(None)).all())
    matched = set()
    for binding, enabled in bindings:
        if not enabled or not signature:
            continue
        try:
            key = decrypt_integration_secret(binding.webhook_token_encrypted or "").encode()
        except (InvalidToken, SecretConfigurationError):
            continue
        expected = hmac.digest(key, gitea_body, "sha256").hex().encode() if gitea_body is not None else key
        if hmac.compare_digest(expected, signature.encode()):
            matched.add(binding.job_id)
    # Preserve existing GitLab integrations without a configured secret. For protected
    # repositories authentication must precede any commit or review side effects.
    if gitea_body is None and bindings and not matched:
        raise HTTPException(403, "GitLab Webhook 密钥验证失败")
    return matched


def enqueue_automatic(db: Session, commit: DevopsCommit, mode: str, *, push_jobs=None, project_id=None):
    """Only create intent inside the business transaction. Jenkins calls happen after commit."""
    if (not commit.repository_id or commit.deleted or not commit.branch_name
            or not re.fullmatch(r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?", commit.commit_sha)):
        return
    jobs = (db.query(DevopsJenkinsJob, JenkinsBinding)
            .join(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
            .join(JenkinsConnection, JenkinsBinding.connection_id == JenkinsConnection.id)
            .filter(DevopsJenkinsJob.repository_id == commit.repository_id,
                    DevopsJenkinsJob.deleted == 0, DevopsJenkinsJob.enabled == 1,
                    JenkinsConnection.enabled == 1, JenkinsConnection.connection_status == "connected",
                    JenkinsBinding.trigger_mode == mode))
    for job, binding in jobs:
        if not fnmatchcase(commit.branch_name, job.branch_pattern or "*"):
            continue
        if mode == "approved" and project_id != binding.project_id:
            continue
        if mode == "push" and job.id not in (push_jobs or set()):
            continue
        key = f"{job.id}:{mode}:{commit.id}"
        if db.query(JenkinsRun.id).filter_by(dedupe_key=key).first():
            continue
        try:
            with db.begin_nested():
                db.add(JenkinsRun(job_id=job.id, commit_id=commit.id, branch_name=commit.branch_name,
                                  dedupe_key=key, trigger_mode=mode, trigger_user="SDLC"))
                db.flush()
        except IntegrityError:
            if not db.query(JenkinsRun.id).filter_by(dedupe_key=key).with_for_update().first():
                raise


def trigger_job(db: Session, job_id: int, actor: User):
    delivery_service.guard_job(db, job_id, manual=True)
    _managed_job(db, job_id)
    run = JenkinsRun(job_id=job_id, trigger_mode="manual", trigger_user=actor.username)
    db.add(run)
    db.flush()
    run_id = run.id
    db.commit()
    return dispatch(db, run_id)


def dispatch(db: Session, run_id: int):
    run = db.query(JenkinsRun).filter_by(id=run_id).with_for_update().populate_existing().one()
    if run.status != "pending":
        db.rollback()
        return run
    # Commit the claim before sending a non-idempotent request. An ambiguous
    # network response must never cause an automatic second build.
    run.status = "dispatching"
    db.commit()
    sending_deployment = False
    try:
        job, binding, connection = _managed_job(db, run.job_id)
        client = JenkinsClient(connection)
        parameters = job_parameters(client.job(job.job_name))
        params = {}
        if run.trigger_mode in {"deploy", "rollback"}:
            params = delivery_service.deployment_parameters(db, run, parameters)
            sending_deployment = True
        elif delivery_service.environment_for_job(db, job.id):
            raise HTTPException(409, "部署任务必须通过交付模块提交")
        elif run.trigger_mode != "manual":
            commit = db.get(DevopsCommit, run.commit_id)
            matches = binding.trigger_mode == run.trigger_mode and fnmatchcase(run.branch_name, job.branch_pattern or "*")
            if run.trigger_mode in {"verify", "package"}:
                from app.services.pull_service import validate_run
                matches = binding.trigger_mode == "manual" and validate_run(db, run, job, commit)
            if (not matches or not commit or commit.deleted
                    or commit.repository_id != job.repository_id or "COMMIT_SHA" not in parameters
                    or (run.trigger_mode == "approved" and commit.review_status != "approved")):
                raise HTTPException(409, "提交或关联规则已经变化，本次自动构建已取消")
            params["COMMIT_SHA"] = commit.commit_sha
            if "SDLC_RUN_ID" in parameters:
                params["SDLC_RUN_ID"] = str(run.id)
            if "BRANCH_NAME" in parameters:
                params["BRANCH_NAME"] = run.branch_name
        run.queue_id = client.trigger(job.job_name, params, parameterized=bool(parameters))
        run.status = "queued"
    except HTTPException as exc:
        run.status = "unknown" if sending_deployment else "error"
        run.last_error = exc.detail
        db.commit()
        raise
    db.commit()
    db.refresh(run)
    return run


def _build_data(job, remote):
    actions = [a for a in (remote.get("actions") or []) if isinstance(a, dict)]
    revision = next((a["lastBuiltRevision"] for a in actions if a.get("lastBuiltRevision")), {})
    sha = revision.get("SHA1")
    branches = revision.get("branch") or []
    branch = str(branches[0].get("name", "")).removeprefix("origin/") if branches else None
    report = next((a for a in actions if a.get("urlName") == "testReport"), {})
    cause = next((c.get("userName") for a in actions for c in a.get("causes", []) if c.get("userName")), None)
    number = int(remote["number"])
    base = f"{job.jenkins_url}{number}/"
    artifacts = []
    for artifact in (remote.get("artifacts") or [])[:100]:
        path = artifact.get("relativePath", "")
        if path and all(p not in {"", ".", ".."} for p in path.split("/")) and "\\" not in path:
            artifacts.append({"name": path, "url": base + "artifact/" + quote(path, safe="/")})
    return {
        "build_number": str(number), "build_url": base, "commit_sha": sha, "branch_name": branch,
        "status": "running" if remote.get("building") else str(remote.get("result") or "unknown").lower(),
        "trigger_user": cause, "duration_seconds": int(remote.get("duration") or 0) // 1000,
        "started_at": datetime.fromtimestamp(remote["timestamp"] / 1000) if remote.get("timestamp") else None,
        "raw_payload": {"test_total": report.get("totalCount"), "test_failed": report.get("failCount"),
                        "artifacts": artifacts},
    }


def _sync_history(db, client, job):
    remote_builds = client.job(job.job_name, history=True).get("builds") or []
    builds = {int(item["number"]): item for item in remote_builds}
    waiting = (db.query(JenkinsRun)
               .filter(JenkinsRun.job_id == job.id, (JenkinsRun.status.in_(["queued", "running"]) |
                        ((JenkinsRun.status == "unknown") & JenkinsRun.queue_id.isnot(None) &
                         JenkinsRun.trigger_mode.in_(["deploy", "rollback", "verify", "package"]))))
               .order_by(JenkinsRun.id).all())
    by_queue = {item["queueId"]: number for number, item in builds.items() if item.get("queueId") is not None}
    tracking = {}
    for run in waiting:
        number = by_queue.get(run.queue_id) or run.build_number
        if not number and run.status == "unknown":
            continue
        if not number:
            try:
                item = client.queue_item(run.queue_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                run.status = "unknown"
                run.last_error = "队列项已过期，请在 Jenkins 核对构建结果"
                continue
            if item.get("cancelled"):
                run.status = "aborted"
                continue
            number = (item.get("executable") or {}).get("number")
        if number:
            number = int(number)
            if number not in builds:
                builds[number] = client.build(job.job_name, number)
            run.build_number = str(number)
            tracking[number] = run

    changes = [_build_data(job, builds[number]) for number in sorted(builds)]
    existing = {b.build_number: b for b in db.query(DevopsJenkinsBuild).filter(
        DevopsJenkinsBuild.job_id == job.id,
        DevopsJenkinsBuild.build_number.in_([item["build_number"] for item in changes]),
    ).with_for_update()}
    commits = {c.commit_sha: c for c in db.query(DevopsCommit.id, DevopsCommit.commit_sha).filter(
        DevopsCommit.deleted == 0, DevopsCommit.repository_id == job.repository_id,
        DevopsCommit.commit_sha.in_([item["commit_sha"] for item in changes if item["commit_sha"]]),
    )}
    for data in changes:
        row = existing.get(data["build_number"])
        if row is None:
            row = DevopsJenkinsBuild(job_id=job.id, job_name=job.job_name)
            db.add(row)
        run = tracking.get(int(data["build_number"]))
        if run:
            run.status = data["status"]
            run.last_error = None
            data["trigger_user"] = run.trigger_user
            if run.commit_id and run.status != "running":
                expected = db.get(DevopsCommit, run.commit_id)
                if not expected or expected.commit_sha != data["commit_sha"]:
                    run.last_error = "实际检出的提交与触发目标不一致或未返回 SHA，未将构建结果写入目标提交"
        elif row.trigger_user:
            # Jenkins reports the service account on later polls, not the SDLC initiator.
            data["trigger_user"] = row.trigger_user
        # Only associate a commit actually reported by Jenkins in this repository.
        match = commits.get(data["commit_sha"])
        row.commit_id = match.id if match else None
        for field, value in data.items():
            setattr(row, field, value)
    return len(changes)


def sync_job(db: Session, job_id: int):
    job, binding, connection = _managed_job(db, job_id)
    try:
        count = _sync_history(db, JenkinsClient(connection), job)
    except (HTTPException, KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
        db.rollback()
        problem = exc if isinstance(exc, HTTPException) else HTTPException(502, "Jenkins 构建数据格式异常")
        binding.last_error = problem.detail
        db.commit()
        raise problem from None
    binding.last_synced_at = datetime.now()
    binding.last_error = None
    db.commit()
    return {"count": count}


def process_jenkins_jobs():
    with SessionLocal() as db:
        pending = [item.id for item in db.query(JenkinsRun.id).filter_by(status="pending").order_by(JenkinsRun.id).limit(50)]
        jobs = [item.id for item in (db.query(DevopsJenkinsJob.id)
                .join(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
                .join(JenkinsConnection, JenkinsConnection.id == JenkinsBinding.connection_id)
                .filter(DevopsJenkinsJob.enabled == 1, DevopsJenkinsJob.deleted == 0,
                        JenkinsConnection.enabled == 1, JenkinsConnection.connection_status == "connected"))]
    for operation, ids in [(dispatch, pending), (sync_job, jobs)]:
        for item_id in ids:
            with SessionLocal() as db:
                try:
                    operation(db, item_id)
                except HTTPException:
                    # A remote failure is recorded per job/run and cannot stop other jobs.
                    continue
                except Exception:
                    logger.error("Jenkins processing failed for %s %s", operation.__name__, item_id)
    from app.services.pull_service import publish_gates
    with SessionLocal() as db:
        try:
            delivery_service.sync_deployments(db)
        except Exception:
            logger.exception("Failed to update deployment records")
    publish_gates()



def _visible(db, query, actor):
    ids = visible_project_ids(db, actor)
    if actor.is_system_admin:
        return query.filter((JenkinsBinding.job_id.is_(None)) | (JenkinsBinding.project_id.in_(ids)))
    return query.filter(JenkinsBinding.project_id.in_(ids))


def list_jobs(db: Session, actor: User):
    latest = db.query(func.max(JenkinsRun.id)).group_by(JenkinsRun.job_id)
    query = (db.query(DevopsJenkinsJob, JenkinsBinding, JenkinsConnection, JenkinsRun)
             .outerjoin(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
             .outerjoin(JenkinsConnection, JenkinsConnection.id == JenkinsBinding.connection_id)
             .outerjoin(JenkinsRun, (JenkinsRun.job_id == DevopsJenkinsJob.id) & JenkinsRun.id.in_(latest))
             .filter(DevopsJenkinsJob.deleted == 0)
             .order_by(DevopsJenkinsJob.id.desc()))
    deploy_ids = {row.job_id for row in db.query(DeliveryEnvironment.job_id)}
    pipelines = db.query(RepositoryPipeline).filter_by(enabled=True)
    pipeline_ids = {j for p in pipelines for j in (p.verify_job_id, p.package_job_id, p.cd_job_id) if j}
    return [dict(_job_read(*row), is_deployment=row[0].id in deploy_ids, is_pipeline=row[0].id in pipeline_ids)
            for row in _visible(db, query, actor)]


def latest_build_statuses(db: Session, actor: User, commit_ids: list[int]) -> dict[int, str]:
    latest = (db.query(func.max(DevopsJenkinsBuild.id))
              .outerjoin(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsBuild.job_id)
              .filter(DevopsJenkinsBuild.commit_id.in_(commit_ids))
              .group_by(DevopsJenkinsBuild.commit_id))
    return dict(db.query(DevopsJenkinsBuild.commit_id, DevopsJenkinsBuild.status)
                .filter(DevopsJenkinsBuild.id.in_(_visible(db, latest, actor))).all())


def list_builds(db: Session, actor: User, job_id: int | None, commit_sha: str | None, commit_id: int | None = None):
    query = (db.query(DevopsJenkinsBuild, JenkinsBinding)
             .outerjoin(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsBuild.job_id))
    if job_id:
        query = query.filter(DevopsJenkinsBuild.job_id == job_id)
    if commit_sha:
        query = query.filter(DevopsJenkinsBuild.commit_sha == commit_sha)
    if commit_id is not None:
        query = query.filter(DevopsJenkinsBuild.commit_id == commit_id)
    query = _visible(db, query, actor).order_by(DevopsJenkinsBuild.id.desc()).limit(200)
    result = []
    for build, binding in query:
        item = DevopsJenkinsBuildRead.model_validate(build).model_dump()
        if binding and build.build_url:
            extra = build.raw_payload or {}
            item.update(project_id=binding.project_id, console_url=build.build_url + "console",
                        test_total=extra.get("test_total"), test_failed=extra.get("test_failed"),
                        artifacts=extra.get("artifacts", []))
        result.append(item)
    return result
