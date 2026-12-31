"""Immutable build candidates, SDLC test evidence, approval and environment history."""
from datetime import datetime, timedelta
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from app.models.business_component import BusinessComponent
from app.models.delivery import DeliveryEnvironment, DeliveryRelease, Deployment
from app.models.devops import DevopsCommit, DevopsJenkinsBuild, DevopsJenkinsJob
from app.models.devops_integration import RepositoryPipeline
from app.models.iteration import Iteration, IterationProject
from app.models.jenkins import JenkinsBinding, JenkinsRun
from app.models.test_case import TestCase
from app.models.test_case_execution import TestCaseExecutionLog
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.gitea_client import check_sha
from app.services.jenkins_client import JenkinsClient, job_parameters
from app.services.project_permission_service import can_manage_project, ensure_test_case_execute_permission
from app.services.repository_access import check_project, require_link, record


DEPLOY_PARAMS = {"ARTIFACT_URL", "ARTIFACT_SHA256", "SDLC_ENVIRONMENT", "SDLC_DEPLOYMENT_ID"}
ACTIVE = {"pending", "dispatching", "queued", "running"}


def _require(condition, reason):
    if not condition:
        raise HTTPException(409, reason)


def _manage(db, pid, actor):
    check_project(db, pid, actor)
    if not can_manage_project(db, pid, actor):
        raise HTTPException(403, "仅项目负责人或系统管理员可管理发布和部署")


def _get(db, model, row_id, *, lock=True):
    query = db.query(model).filter_by(id=row_id)
    if lock:
        query = query.populate_existing().with_for_update()
    row = query.first()
    if not row:
        raise HTTPException(404, "未找到交付记录")
    return row


def _save_unique(db, message):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, message) from None


def _job(db, job_id, project_id):
    from app.services.jenkins_service import _managed_job
    job, binding, connection = _managed_job(db, job_id)
    _require(binding.project_id == project_id, "Job 不属于所选项目")
    link = require_link(db, job.repository_id, None)
    _require(link.project_id == project_id, "仓库未关联所选项目")
    return job, binding, JenkinsClient(connection)


def environment_for_job(db, job_id):
    return db.query(DeliveryEnvironment).filter_by(job_id=job_id).one_or_none()


def pipeline_job(db, job_id):
    return db.query(RepositoryPipeline.id).filter(RepositoryPipeline.enabled.is_(True), or_(
        RepositoryPipeline.verify_job_id == job_id, RepositoryPipeline.package_job_id == job_id)).first()


def guard_job(db, job_id, *, manual=False):
    _get(db, DevopsJenkinsJob, job_id)
    if environment_for_job(db, job_id):
        raise HTTPException(409, "此 Job 已用于环境部署，只能从交付模块操作")
    if not manual and pipeline_job(db, job_id):
        raise HTTPException(409, "该 Job 正在用于流水线，请先修改流水线配置")


def create_environment(db, actor, data):
    _manage(db, data.project_id, actor)
    _get(db, DevopsJenkinsJob, data.job_id)
    job, binding, client = _job(db, data.job_id, data.project_id)
    _require(binding.trigger_mode == "manual" and not pipeline_job(db, job.id), "请使用独立的部署 Job")
    aliases = db.query(DevopsJenkinsJob.id).filter(DevopsJenkinsJob.jenkins_url == job.jenkins_url,
                                                   DevopsJenkinsJob.id != job.id, DevopsJenkinsJob.deleted == 0)
    _require(not aliases.with_for_update().first(), "此远端 Job 已通过其他连接登记，请先解除重复的关联")
    _require(not db.query(JenkinsRun.id).filter(JenkinsRun.job_id == job.id, JenkinsRun.status.in_(ACTIVE)).first(),
             "该 Job 尚有未完成的构建")
    params = job_parameters(client.job(job.job_name))
    _require(DEPLOY_PARAMS <= params, "部署 Job 缺少字符串参数 " + "、".join(sorted(DEPLOY_PARAMS - params)))
    env = DeliveryEnvironment(**data.model_dump(), repository_id=job.repository_id)
    db.add(env)
    record(db, data.project_id, job.repository_id, actor, "environment.create", name=data.name, job_id=data.job_id)
    _save_unique(db, "环境名称已存在，或该 Job 已用于其他环境")
    db.refresh(env)
    return env


def toggle_environment(db, actor, env_id, enabled):
    env = _get(db, DeliveryEnvironment, env_id)
    _manage(db, env.project_id, actor)
    _require(not env.pending_deployment_id, "请先核对未完成的部署")
    env.enabled = enabled
    record(db, env.project_id, env.repository_id, actor, "environment.configure", environment_id=env.id, enabled=enabled)
    db.commit()
    db.refresh(env)
    return env


def _check_source(db, pid, build, artifact, *, rollback=False):
    _require(build.status == "success" and build.commit_id and build.job_id, "请选择已核对检出提交的成功构建")
    job, _, client = _job(db, build.job_id, pid)
    _require(not environment_for_job(db, job.id), "不能从部署任务创建发布版本")
    commit = db.get(DevopsCommit, build.commit_id)
    _require(commit and not commit.deleted and commit.repository_id == job.repository_id
             and commit.commit_sha == build.commit_sha, "无法核对构建对应的提交")
    check_sha(commit.commit_sha)
    rule = db.query(RepositoryPipeline).filter_by(repository_id=job.repository_id, enabled=True).order_by(RepositoryPipeline.id.desc()).first()
    if rule and not rollback:
        _require(rule.verify_job_id != build.job_id, "PR 验证 Job 不能作为发布构建")
        if rule.package_job_id:
            _require(rule.package_job_id == job.id and _is_package(db, build),
                     "此仓库已启用打包流水线，请选择合并后生成的制品")
    payload = build.raw_payload or {}
    _require(not payload.get("test_failed"), "构建报告存在失败用例")
    _require(any(file.get("name") == artifact for file in payload.get("artifacts", [])), "所选制品不属于该构建")
    return job, client.artifact_digest(job.job_name, build.build_number, artifact)


def _service_name(artifact: str) -> str:
    """Derive a stable service key from the InnovateX package name."""
    name = artifact.rsplit("/", 1)[-1]
    match = re.search(r"(?:^|[-_])((?:inventory|meeting|notice)-service)(?:[-_]\d+)?(?:[-_][a-f0-9]{40})?\.zip$", name)
    return match.group(1) if match else name.rsplit(".", 1)[0]


def _release_artifacts(release):
    """Return all immutable artifacts, including legacy single-artifact releases."""
    rows = release.artifacts or []
    if rows:
        return rows
    return [{"build_id": release.build_id, "artifact": release.artifact, "artifact_url": release.artifact_url,
             "digest": release.digest, "repository_id": release.repository_id, "commit_id": release.commit_id,
             "commit_sha": release.commit_sha, "service": _service_name(release.artifact)}]


def _artifacts_json(release):
    return json.dumps([
        {"service": item.get("service") or _service_name(item["artifact"]), "artifact": item["artifact"],
         "url": item["artifact_url"], "sha256": item["digest"], "commit_sha": item["commit_sha"],
         "build_id": item["build_id"]} for item in _release_artifacts(release)], separators=(",", ":"))


def _is_package(db, build):
    from app.models.devops_integration import ChangeRequest
    return db.query(ChangeRequest.id).join(JenkinsRun, ChangeRequest.package_run_id == JenkinsRun.id).filter(
        ChangeRequest.state == "merged", ChangeRequest.merge_sha == build.commit_sha,
        JenkinsRun.job_id == build.job_id, JenkinsRun.build_number == build.build_number,
        JenkinsRun.status == "success", JenkinsRun.commit_id == build.commit_id).first() is not None


def create_release(db, actor, data):
    _manage(db, data.project_id, actor)
    component_name = None
    if data.component_id:
        component_name = db.query(BusinessComponent.name).filter_by(
            id=data.component_id, project_id=data.project_id, enabled=True).scalar()
        _require(component_name, "请选择当前项目的有效业务组件")
    if data.iteration_id:
        _require(db.query(IterationProject).join(Iteration, Iteration.id == IterationProject.iteration_id)
                 .filter(IterationProject.project_id == data.project_id, Iteration.id == data.iteration_id,
                         Iteration.deleted == 0).first(), "迭代不属于所选项目")
    _require(not db.query(DeliveryRelease.id).filter_by(project_id=data.project_id, version=data.version).first(),
             "项目中已存在该版本")
    selections = data.artifacts or ([{"build_id": data.build_id, "artifact": data.artifact}]
                                    if data.build_id and data.artifact else [])
    _require(selections, "请选择至少一个构建制品")
    verified = []
    for selection in selections:
        build_id = selection.build_id if hasattr(selection, "build_id") else selection["build_id"]
        artifact_name = selection.artifact if hasattr(selection, "artifact") else selection["artifact"]
        build = _get(db, DevopsJenkinsBuild, build_id, lock=False)
        job, (url, digest) = _check_source(db, data.project_id, build, artifact_name)
        verified.append({"build_id": build.id, "artifact": artifact_name, "service": _service_name(artifact_name), "artifact_url": url,
                         "digest": digest, "repository_id": job.repository_id, "commit_id": build.commit_id,
                         "commit_sha": build.commit_sha})
    first = verified[0]
    row = DeliveryRelease(**{k: v for k, v in data.model_dump().items() if k not in {"build_id", "artifact", "artifacts"}},
                          build_id=first["build_id"], artifact=first["artifact"], artifact_url=first["artifact_url"],
                          digest=first["digest"], artifacts=verified, component_name=component_name,
                          repository_id=first["repository_id"], commit_id=first["commit_id"],
                          commit_sha=first["commit_sha"], created_by=actor.id)
    db.add(row)
    record(db, row.project_id, row.repository_id, actor, "release.create", version=row.version, build_id=row.build_id,
           digest=first["digest"])
    _save_unique(db, "项目中已存在该版本")
    db.refresh(row)
    return row


def verify_artifact(db, release, *, rollback=False):
    for item in _release_artifacts(release):
        build = _get(db, DevopsJenkinsBuild, item["build_id"], lock=False)
        job, (url, digest) = _check_source(db, release.project_id, build, item["artifact"], rollback=rollback)
        _require(job.repository_id == item.get("repository_id", release.repository_id) and build.commit_id == item.get("commit_id")
                 and item.get("commit_sha") == build.commit_sha and item.get("artifact_url") == url
                 and item.get("digest") == digest, "构建来源或制品摘要已变化，禁止部署")


def _test_snapshot(db, release, deployment, test_run_id):
    _require(deployment and deployment.status == "success" and deployment.release_id == release.id,
             "请先成功部署此版本至测试环境")
    from app.services.agent_policy import release_gate
    release_gate(db, deployment, test_run_id)
    run = _get(db, TestRun, test_run_id)
    _require(run.project_id == release.project_id and not run.deleted and run.status == "finished"
             and run.actual_completed_at and run.actual_completed_at >= deployment.finished_at,
             "请在测试部署后完成同项目的测试单")
    if release.iteration_id:
        _require(run.iteration_id == release.iteration_id, "测试单迭代与发布单不一致")
    rows = (db.query(TestRunCase, TestCase).outerjoin(TestCase, TestCase.id == TestRunCase.test_case_id)
            .filter(TestRunCase.test_run_id == run.id).order_by(TestRunCase.id).all())
    _require(rows and all(case and not case.deleted and case.project_id == run.project_id
                          and result.result == "passed" and result.execute_time
                          and result.execute_time >= deployment.finished_at for result, case in rows),
             "测试单存在未通过、不可用或早于该次部署执行的用例")
    last_log = db.query(func.max(TestCaseExecutionLog.id)).filter_by(test_run_id=run.id).scalar()
    snapshot = [run.id, run.iteration_id, run.actual_started_at, run.actual_completed_at, last_log,
                [[r.id, r.test_case_id, r.result, r.execute_time, r.tester_id] for r, _ in rows]]
    return {"test_run_id": run.id, "deployment_id": deployment.id, "case_count": len(rows),
            "digest": release.digest, "completed_at": run.actual_completed_at.isoformat(),
            "fingerprint": hashlib.sha256(json.dumps(snapshot, default=str).encode()).hexdigest()}


def _verify_evidence(db, release):
    proof = release.evidence
    _require(proof, "请先关联已通过的测试单")
    deployment = db.get(Deployment, proof["deployment_id"])
    latest = _test_snapshot(db, release, deployment, proof["test_run_id"])
    _require(all(proof.get(k) == value for k, value in latest.items()), "测试执行记录已变化，请重新确认和审批")


def _ensure_idle(db, rid):
    in_progress = (db.query(Deployment.id).filter(Deployment.release_id == rid,
                   Deployment.status.in_(ACTIVE | {"unknown"})).with_for_update().first())
    _require(not in_progress, "此版本存在未完成的部署，请先核对部署结果")


def confirm_tests(db, actor, release_id, test_run_id):
    release = _get(db, DeliveryRelease, release_id)
    check_project(db, release.project_id, actor)
    ensure_test_case_execute_permission(db, release.project_id, actor)
    _ensure_idle(db, release_id)
    _require(release.status != "released", "已发布版本不能变更测试证据")
    target = (db.query(Deployment).join(DeliveryEnvironment, DeliveryEnvironment.id == Deployment.environment_id)
              .filter(Deployment.release_id == release_id, DeliveryEnvironment.kind == "test",
                      Deployment.status == "success").order_by(Deployment.id.desc()).first())
    proof = _test_snapshot(db, release, target, test_run_id)
    release.evidence = {**proof, "confirmed_by": actor.id, "confirmed_at": datetime.now().isoformat()}
    release.status = "verified"
    release.decision_by = release.decision_at = release.decision_remark = release.submitted_by = None
    record(db, release.project_id, release.repository_id, actor, "release.verify", release_id=release.id, **proof)
    db.commit()
    db.refresh(release)
    return release


def approval(db, actor, rid, decision=None):
    row = _get(db, DeliveryRelease, rid)
    _manage(db, row.project_id, actor)
    _ensure_idle(db, rid)
    _require(db.query(DeliveryEnvironment.id).filter_by(
        project_id=row.project_id, repository_id=row.repository_id, kind="production", enabled=True
    ).first(), "此仓库未启用生产环境，测试通过后即可完成交付，无需审批")
    if decision is None:
        _require(row.status in {"verified", "rejected"}, "请完成测试验证后再申请发布")
        _verify_evidence(db, row)
        row.submitted_by = actor.id
        row.status = "pending"
        row.decision_at = row.decision_by = row.decision_remark = None
    else:
        _require(row.status == "pending", "该版本未处于待审批状态")
        if actor.id == row.submitted_by:
            raise HTTPException(403, "请由申请人以外的项目负责人或管理员审批")
        if decision.decision == "approve":
            _verify_evidence(db, row)
            row.status = "approved"
        else:
            _require(decision.remark, "驳回时请填写原因")
            row.status = "rejected"
        row.decision_at = datetime.now()
        row.decision_by = actor.id
        row.decision_remark = decision.remark
    record(db, row.project_id, row.repository_id, actor, "release." + row.status,
           release_id=row.id, remark=row.decision_remark)
    db.commit()
    db.refresh(row)
    return row


def _preflight(db, env, release, rollback):
    _require(env.enabled and env.project_id == release.project_id and env.repository_id == release.repository_id,
             "环境不可用或仓库归属不匹配")
    if not rollback and env.kind == "production":
        _require(release.status in {"approved", "released"} and release.decision_by
                 and release.decision_by != release.submitted_by, "生产环境只允许部署已审批版本")
        _verify_evidence(db, release)
    if not rollback and env.kind == "test":
        _require(release.status != "released", "已发布版本不能重新进入测试")
    verify_artifact(db, release, rollback=rollback)


def enqueue(db, actor, release_id, env_id, *, origin=None, reason=""):
    release = _get(db, DeliveryRelease, release_id)
    _manage(db, release.project_id, actor)
    _ensure_idle(db, release_id)
    env = _get(db, DeliveryEnvironment, env_id)
    _require(not env.pending_deployment_id, "该环境已有部署正在进行")
    if origin:
        _require(env.current_deployment_id == origin.id, "当前版本已变化，不能回滚历史部署")
    _preflight(db, env, release, bool(origin))
    action = "rollback" if origin else "deploy"
    run = JenkinsRun(job_id=env.job_id, trigger_mode=action, trigger_user=actor.username)
    db.add(run)
    db.flush()
    deployment = Deployment(project_id=release.project_id, release_id=release.id, environment_id=env.id,
                            requested_by=actor.id, reason=reason, action=action, run_id=run.id,
                            previous_id=env.current_deployment_id,
                            snapshot={"version": release.version, "digest": release.digest,
                                      "evidence": release.evidence, "approval": release.decision_by,
                                      "environment": env.name, "job_id": env.job_id})
    db.add(deployment)
    db.flush()
    env.pending_deployment_id = deployment.id
    record(db, env.project_id, env.repository_id, actor, "deployment." + action, deployment_id=deployment.id,
           release_id=release.id, reason=reason, environment=env.name)
    db.commit()
    db.refresh(deployment)
    return deployment


def rollback(db, actor, deployment_id, reason):
    origin = _get(db, Deployment, deployment_id, lock=False)
    _manage(db, origin.project_id, actor)
    previous = db.get(Deployment, origin.previous_id) if origin.previous_id else None
    _require(previous and previous.status == "success" and previous.environment_id == origin.environment_id,
             "没有可回滚的上一个成功版本")
    return enqueue(db, actor, previous.release_id, origin.environment_id, origin=origin, reason=reason)


def deployment_parameters(db, run, available):
    row = db.query(Deployment).filter_by(run_id=run.id).one_or_none()
    _require(row and DEPLOY_PARAMS <= available, "找不到部署记录或参数已变化")
    release = _get(db, DeliveryRelease, row.release_id)
    env = _get(db, DeliveryEnvironment, row.environment_id)
    actor = db.get(User, row.requested_by)
    _require(actor and not actor.deleted and actor.is_active, "部署申请人已停用")
    _manage(db, env.project_id, actor)
    _require(env.pending_deployment_id == row.id and run.job_id == env.job_id
             and env.current_deployment_id == row.previous_id, "环境记录已变化")
    _preflight(db, env, release, row.action == "rollback")
    artifacts = _release_artifacts(release)
    _require(len(artifacts) == 1 or "ARTIFACTS_JSON" in available, "多制品部署需要 Job 支持 ARTIFACTS_JSON")
    data = {"ARTIFACT_URL": release.artifact_url, "ARTIFACT_SHA256": release.digest, "SDLC_ENVIRONMENT": env.name,
            "SDLC_DEPLOYMENT_ID": str(row.id), "COMMIT_SHA": release.commit_sha,
            "SDLC_VERSION": release.version, "SDLC_ACTION": row.action}
    if "ARTIFACTS_JSON" in available:
        data["ARTIFACTS_JSON"] = _artifacts_json(release)
    return {k: v for k, v in data.items() if k in available}


def reconcile(db, actor, deployment_id, data):
    source = _get(db, Deployment, deployment_id, lock=False)
    _manage(db, source.project_id, actor)
    run = _get(db, JenkinsRun, source.run_id)
    release = _get(db, DeliveryRelease, source.release_id)
    row = _get(db, Deployment, deployment_id)
    env = _get(db, DeliveryEnvironment, row.environment_id)
    _require(env.pending_deployment_id == row.id and (
        run.status == "unknown" or (run.status == "dispatching" and
                                    run.create_time < datetime.now() - timedelta(minutes=15))),
        "仅未确认结果或长时间未获响应的部署可以核对")
    _require(bool(data.build_number) != data.confirmed_not_started, "请提供构建编号或明确确认远端未执行")
    if data.confirmed_not_started:
        run.status = "aborted"
        run.last_error = "管理员核实远端未执行，已解除环境锁"
    else:
        job, _, client = _job(db, env.job_id, row.project_id)
        result = client.deployment_result(job.job_name, data.build_number)
        params = {p.get("name"): p.get("value") for a in result.get("actions") or [] if isinstance(a, dict)
                  for p in a.get("parameters") or [] if isinstance(p, dict)}
        _require(result.get("number") == data.build_number and not result.get("building")
                 and (not run.queue_id or run.queue_id == result.get("queueId"))
                 and params.get("SDLC_DEPLOYMENT_ID") == str(row.id)
                 and params.get("SDLC_ENVIRONMENT") == env.name and params.get("ARTIFACT_URL") == release.artifact_url
                 and params.get("ARTIFACT_SHA256") == release.digest, "远端构建未结束或参数与部署记录不一致")
        if "ARTIFACTS_JSON" in params:
            _require(params.get("ARTIFACTS_JSON") == _artifacts_json(release), "远端构建的制品清单与部署记录不一致")
        status = str(result.get("result") or "").lower()
        _require(status in {"success", "aborted", "failure", "unstable", "not_built"}, "未获得明确构建结果")
        run.status = status
        run.last_error = None
        run.build_number = str(data.build_number)
    record(db, row.project_id, env.repository_id, actor, "deployment.reconcile",
           deployment_id=row.id, build_number=run.build_number, result=run.status, reason=data.reason)
    db.flush()
    sync_deployments(db, deployment_id)
    db.refresh(row)
    return row


def _qa_links(db, run, row, release):
    job = db.get(DevopsJenkinsJob, run.job_id)
    if not job or job.job_name != "InnovateX-CD-QA" or not run.build_number:
        return []
    try:
        _, _, client = _job(db, job.id, row.project_id)
        report = client._request(f"/job/InnovateX-CD-QA/{int(run.build_number)}/artifact/deployment.json")[0]
        if report.get("deployment") != str(row.id) or report.get("success") is not True:
            return []
        links = []
        artifacts = _release_artifacts(release)
        if len(report["services"]) != len(artifacts):
            return []
        for service, item in zip(report["services"], artifacts):
            if (service["sha256"] != item["digest"] or service["site"] != _service_name(item["artifact"])
                    or not re.fullmatch(r"http://127[.]0[.]0[.]1:810[123]/", service["url"])):
                return []
            links.append({"name": service["site"], "url": service["url"]})
        return links
    except (HTTPException, KeyError, TypeError, ValueError):
        # Optional report metadata must never leave a completed environment locked.
        return []


def sync_deployments(db, deployment_id=None):
    pending = db.query(Deployment.id, Deployment.release_id).filter(Deployment.status.in_(ACTIVE | {"unknown"}))
    if deployment_id:
        pending = pending.filter(Deployment.id == deployment_id)
    for row_id, release_id in pending.order_by(Deployment.release_id).all():
        release = _get(db, DeliveryRelease, release_id)
        row = _get(db, Deployment, row_id)
        run = db.get(JenkinsRun, row.run_id)
        if not run or row.status == run.status:
            continue
        env = _get(db, DeliveryEnvironment, row.environment_id)
        if env.pending_deployment_id != row.id:
            continue
        row.status = run.status
        if row.status in ACTIVE or row.status == "unknown":
            continue
        env.pending_deployment_id = None
        row.finished_at = datetime.now()
        if row.status == "success":
            if links := _qa_links(db, run, row, release):
                row.snapshot = {**row.snapshot, "services": links}
            env.current_deployment_id = row.id
            if row.action == "deploy":
                if env.kind == "test":
                    release.status = "testing"
                    release.evidence = None
                    release.submitted_by = release.decision_by = release.decision_at = release.decision_remark = None
                elif env.kind == "production":
                    release.status = "released"
        record(db, env.project_id, env.repository_id, None, "deployment." + row.status,
               deployment_id=row.id, release_id=row.release_id, run_id=run.id, environment=env.name)
    db.commit()
