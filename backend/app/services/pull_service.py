"""Branch and change request orchestration for project-linked repositories."""
from datetime import datetime, timedelta

from fastapi import HTTPException

from app.db.session import SessionLocal
from app.models.devops import DevopsCommit, DevopsJenkinsBuild, DevopsJenkinsJob, DevopsRepository, DevopsCommitLink
from app.models.devops_integration import ChangeRequest, RepositoryLink, RepositoryPipeline
from app.models.jenkins import JenkinsBinding, JenkinsRun
from app.services import devops_service, repository_service
from app.services.git_client import check_branch, check_sha
from app.services.gitea_merge import branch_repo
from app.services.jenkins_client import JenkinsClient, job_parameters
from app.services.project_permission_service import visible_project_ids
from app.services.repository_access import record, remote_for, require_link
from app.services.review_commit_service import reviews_for_commits


RETRYABLE_PACKAGE_STATES = {"failure", "error", "aborted", "unstable", "not_built"}


def branches(db, rid, actor, page):
    link = require_link(db, rid, actor)
    source = remote_for(db, link)
    rows = source.branches(link.full_name, page)
    return [{"name": row["name"], "sha": (row.get("commit") or {}).get("id"),
             "protected": bool(row.get("protected")), "is_default": row["name"] == db.get(DevopsRepository, rid).default_branch,
             "links": devops_service.resolve_commit_references(db, row["name"], project_id=link.project_id)}
            for row in rows]


def create_branch(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True)
    source = remote_for(db, link, actor=actor) if actor else remote_for(db, link)
    params = {"new_branch_name": check_branch(data.name), "old_branch_name": check_branch(data.source)}
    branch = source.create_branch(link.full_name, **params)
    record(db, link.project_id, rid, actor, "branch.create", git_username=source.username, **params)
    db.commit()
    return {"name": branch["name"], "sha": (branch.get("commit") or {}).get("id")}


def pipeline_for(db, rid, target_branch=None):
    query = db.query(RepositoryPipeline).filter_by(repository_id=rid)
    if target_branch:
        query = query.filter_by(target_branch=target_branch)
    return query.first()


def configure(db, rid, actor, data):
    from app.services.jenkins_service import _managed_job
    from app.services.delivery_service import guard_job, environment_for_job
    link = require_link(db, rid, actor, manage=True, lock=True)
    check_branch(data.target_branch)
    if data.enabled:
        if not data.verify_job_id and not data.package_job_id:
            raise HTTPException(422, "请选择验证或打包 Job")
        if data.publish_status and not data.verify_job_id:
            raise HTTPException(422, "回写检查结果需要配置验证 Job")
        if data.verify_job_id and data.package_job_id == data.verify_job_id:
            raise HTTPException(422, "验证和打包需要使用不同的 Job")
        for job_id in filter(None, [data.verify_job_id, data.package_job_id]):
            guard_job(db, job_id, manual=True)
            job, binding, connection = _managed_job(db, job_id)
            if job.repository_id != rid or binding.project_id != link.project_id or binding.trigger_mode != "manual":
                raise HTTPException(409, "流水线必须选择同项目、同仓库且未配置其他自动触发的 Job")
            params = job_parameters(JenkinsClient(connection).job(job.job_name))
            if "COMMIT_SHA" not in params:
                raise HTTPException(422, "流水线 Job 必须定义 COMMIT_SHA 字符串参数")
    if data.auto_deploy_test and not data.cd_job_id:
        raise HTTPException(422, "启用自动部署测试环境时必须选择 CD 部署 Job")
    if data.cd_job_id:
        if data.cd_job_id in {data.verify_job_id, data.package_job_id}:
            raise HTTPException(409, "CD 部署 Job 不能与验证或打包 Job 相同")
        cd_job, cd_binding, _ = _managed_job(db, data.cd_job_id)
        environment = environment_for_job(db, data.cd_job_id)
        if (cd_job.repository_id != rid or cd_binding.project_id != link.project_id or
                not environment or environment.project_id != link.project_id or
                environment.repository_id != rid or environment.kind != "test"):
            raise HTTPException(409, "CD Job 必须绑定当前项目仓库的测试环境")
    pipeline = pipeline_for(db, rid, data.target_branch) or RepositoryPipeline(repository_id=rid)
    for key, value in data.model_dump().items():
        setattr(pipeline, key, value)
    db.add(pipeline)
    record(db, link.project_id, rid, actor, "pipeline.configure", **data.model_dump())
    db.commit()
    return {"repository_id": rid, **data.model_dump()}


def pipelines(db, actor):
    query = (db.query(RepositoryPipeline)
             .join(RepositoryLink, RepositoryLink.repository_id == RepositoryPipeline.repository_id)
             .filter(RepositoryLink.project_id.in_(visible_project_ids(db, actor))))
    return [{"repository_id": p.repository_id, "target_branch": p.target_branch, "enabled": p.enabled,
             "verify_job_id": p.verify_job_id, "package_job_id": p.package_job_id,
             "cd_job_id": p.cd_job_id, "auto_deploy_test": p.auto_deploy_test,
             "publish_status": p.publish_status}
            for p in query]


def _enqueue(db, pr, pipeline, commit, mode, *, retry=False):
    if not pipeline or not pipeline.enabled or pipeline.target_branch != pr.target_branch:
        return
    verify = mode == "verify"
    job_id = pipeline.verify_job_id if verify else pipeline.package_job_id
    if not job_id or not commit or commit.deleted:
        return
    existing_id = pr.verify_run_id if verify else pr.package_run_id
    previous = db.get(JenkinsRun, existing_id) if existing_id else None
    if previous and previous.commit_id == commit.id and previous.job_id == job_id:
        if not retry:
            return
        if previous.status in {"pending", "dispatching", "queued", "running"}:
            raise HTTPException(409, "已有构建正在执行")
    run = JenkinsRun(job_id=job_id, commit_id=commit.id, trigger_mode=mode, trigger_user="SDLC",
                     branch_name=pr.head_branch if verify else pr.target_branch)
    db.add(run)
    db.flush()
    if verify:
        pr.verify_run_id = run.id
    else:
        pr.package_run_id = run.id


def validate_run(db, run, job, commit):
    column = ChangeRequest.verify_run_id if run.trigger_mode == "verify" else ChangeRequest.package_run_id
    pr = db.query(ChangeRequest).filter(column == run.id).first()
    if not pr:
        return False
    pipeline = pipeline_for(db, job.repository_id, pr.target_branch)
    if (not commit or not pipeline or not pipeline.enabled or pipeline.target_branch != pr.target_branch
            or pr.repository_id != job.repository_id or commit.repository_id != job.repository_id):
        return False
    if run.trigger_mode == "verify":
        return pr.state == "open" and pr.head_sha == commit.commit_sha and pipeline.verify_job_id == run.job_id
    return pr.state == "merged" and pr.merge_sha == commit.commit_sha and pipeline.package_job_id == run.job_id


def _check_source(link, data):
    head, base = data.get("head") or {}, data.get("base") or {}
    if any(branch_repo(side) != link.remote_id for side in (head, base)):
        raise HTTPException(409, "此接入只处理同仓库合并请求，跨仓库代码请在 Git 平台核对")
    return check_sha(head.get("sha")), check_branch(head.get("ref")), check_branch(base.get("ref"))


def _snapshot(db, link, client, data, *, trigger=False):
    sha, branch, target = _check_source(link, data)
    rid = link.repository_id
    number = int(data["number"])
    row = db.query(ChangeRequest).filter_by(repository_id=rid, number=number).with_for_update().first()
    if not row:
        row = ChangeRequest(repository_id=rid, number=number)
    if row.head_sha != sha or row.target_branch != target:
        row.published = row.last_error = row.verify_run_id = None
    row.title = (data.get("title") or "")[:500]
    row.head_sha, row.head_branch, row.target_branch = sha, branch, target
    row.state = "merged" if data.get("merged") else data.get("state", "open")
    row.mergeable = data.get("mergeable") is True and not data.get("draft")
    row.synced_at = datetime.now()
    raw_commits = client.pull_commits(link.full_name, number, 1)
    if not isinstance(raw_commits, list) or len(raw_commits) > 50 or not raw_commits:
        raise HTTPException(409, "无法获取完整的合并请求提交")
    if len(raw_commits) == 50 and client.pull_commits(link.full_name, number, 2):
        raise HTTPException(409, "单次评审最多 50 个提交，请拆分合并请求")
    if raw_commits[0].get("sha") == sha:
        raw_commits.reverse()
    if raw_commits[-1].get("sha") != sha:
        raise HTTPException(409, "合并请求的提交列表不完整或已更新，请重新同步")
    commits = []
    for item in raw_commits:
        commit = repository_service.save_commit(db, client, link, item, branch)
        if not commit:
            raise HTTPException(409, "合并请求包含已清理的提交，请核对仓库")
        commits.append(commit)
    row.commit_ids = [item.id for item in commits]
    row.links = repository_service.pull_links(db, row.commit_ids)
    db.add(row)
    db.flush()
    pipeline = pipeline_for(db, rid, target)
    if row.state == "open" and trigger:
        _enqueue(db, row, pipeline, commits[-1], "verify")
    if row.state == "merged" and data.get("merge_commit_sha"):
        row.merge_sha = check_sha(data["merge_commit_sha"])
        metadata = client.commit(link.full_name, row.merge_sha)
        if metadata.get("sha") != row.merge_sha:
            raise HTTPException(409, "无法确认目标分支实际合并的提交")
        landed = repository_service.save_commit(db, client, link, metadata, target, pull=data)
        if trigger:
            _enqueue(db, row, pipeline, landed, "package")
    return row


def receive_pull(db, link, client, payload):
    number = (payload.get("pull_request") or {}).get("number") or payload.get("number")
    if not isinstance(number, int) or number <= 0:
        raise HTTPException(422, "合并请求缺少编号")
    # Fetch the current remote revision. Old webhook deliveries may arrive out of order.
    data = client.pull(link.full_name, number)
    if data.get("number") != number:
        raise HTTPException(409, "合并请求编号不一致")
    return _snapshot(db, link, client, data, trigger=True)


def create_pull(db, rid, actor, data):
    link = require_link(db, rid, actor, manage=True, lock=True)
    client = remote_for(db, link, actor=actor)
    if check_branch(data.head) == check_branch(data.base):
        raise HTTPException(422, "源分支和目标分支不能相同")
    remote = client.create_pull(link.full_name, data)
    pr = _snapshot(db, link, client, remote, trigger=True)
    record(db, link.project_id, rid, actor, "pull.create", git_username=client.username, number=pr.number)
    db.commit()
    return describe(db, pr, link)


def sync_pulls(db, rid, actor, page):
    link = require_link(db, rid, actor, manage=True, lock=True)
    client = remote_for(db, link)
    rows = client.pulls(link.full_name, page)
    count = 0
    for data in rows:
        if branch_repo(data.get("head") or {}) != link.remote_id:
            continue
        _snapshot(db, link, client, data)
        count += 1
    record(db, link.project_id, rid, actor, "pull.sync", count=count)
    db.commit()
    return {"count": count}


def commit_checks(db, pr):
    commits = {c.id: c for c in db.query(DevopsCommit.id, DevopsCommit.commit_sha, DevopsCommit.title,
                                         DevopsCommit.is_merge_only, DevopsCommit.deleted)
               .filter(DevopsCommit.repository_id == pr.repository_id, DevopsCommit.id.in_(pr.commit_ids))}
    reviews = reviews_for_commits(db, pr.commit_ids)
    refs = {cid: [] for cid in pr.commit_ids}
    for ref in db.query(DevopsCommitLink).filter(DevopsCommitLink.commit_id.in_(pr.commit_ids)):
        review = reviews.get(ref.commit_id, {}).get((ref.object_type, ref.object_id))
        refs[ref.commit_id].append({"object_type": ref.object_type, "object_id": ref.object_id,
                                    "status": review.status if review else "unsubmitted"})
    result = []
    for cid in pr.commit_ids:
        commit = commits.get(cid)
        skipped = bool(commit and commit.is_merge_only)
        items = refs[cid] if commit and not commit.deleted and not skipped else []
        states = {item["status"] for item in items}
        status = ("skipped" if skipped else "unlinked" if not items else "rejected" if "rejected" in states
                  else "approved" if states == {"approved"} else "unsubmitted" if "unsubmitted" in states else "open")
        result.append({"id": cid, "sha": commit.commit_sha if commit else "",
                       "title": commit.title if commit else "提交不可用", "links": items, "status": status})
    return result


def evaluate(db, pr, link=None, *, include_remote=True):
    link = link or db.query(RepositoryLink).filter_by(repository_id=pr.repository_id).one()
    policy = repository_service.merge_policy(link)
    pipeline = pipeline_for(db, pr.repository_id, pr.target_branch)
    head_id = pr.commit_ids[-1]
    details = commit_checks(db, pr)
    states = [row["status"] for row in details if row["status"] != "skipped"]
    linked = len(states) - states.count("unlinked")
    approved = states.count("approved") == len(states)
    run = db.get(JenkinsRun, pr.verify_run_id) if pr.verify_run_id else None
    status = run.status if run else "not_built"
    build = None
    if run and run.build_number:
        build = db.query(DevopsJenkinsBuild).filter_by(job_id=run.job_id, build_number=run.build_number).first()
    configured = bool(pipeline and pipeline.enabled and pipeline.verify_job_id and pipeline.target_branch == pr.target_branch)
    passed = bool(configured and run and run.job_id == pipeline.verify_job_id and run.status == "success"
                  and build and build.commit_id == head_id and build.commit_sha == pr.head_sha and build.status == "success"
                  and not (build.raw_payload or {}).get("test_failed"))
    remote_ok = pr.mergeable or not include_remote
    ready = (pr.state == "open" and remote_ok
             and (not link.require_work_item or linked == len(states))
             and (not link.require_code_review or approved)
             and (not link.require_build or passed))
    failed = (not remote_ok or pr.state != "open" or (link.require_code_review and "rejected" in states)
              or (link.require_build and status in {"error", "aborted", "failure", "unstable", "success"} and not passed))
    checking = status in {"pending", "dispatching", "queued", "running"}
    state = "success" if ready else "failure" if failed else "checking" if checking else "pending"
    return {"review_passed": approved, "build_passed": passed, "ready": ready, "state": state,
            "policy": policy, "commits": details, "total": len(states), "linked": linked,
            "approved": states.count("approved"),
            "build_status": status, "configured": configured, "reviews": states,
            "build_id": build.id if build else None, "run_error": run.last_error if run else None}


def describe(db, pr, link):
    repo = db.get(DevopsRepository, pr.repository_id)
    package = db.get(JenkinsRun, pr.package_run_id) if pr.package_run_id else None
    can_package = False
    if (pr.state == "merged" and pr.merge_sha
            and (not package or package.status in RETRYABLE_PACKAGE_STATES)):
        pipeline = pipeline_for(db, pr.repository_id, pr.target_branch)
        can_package = bool(pipeline and pipeline.enabled and pipeline.package_job_id)
    resource = {"gitlab": "-/merge_requests", "github": "pull"}.get(repo.provider, "pulls")
    return {"id": pr.id, "repository_id": pr.repository_id, "project_id": link.project_id, "number": pr.number,
            "title": pr.title, "head_sha": pr.head_sha, "merge_sha": pr.merge_sha, "state": pr.state,
            "url": f"{repo.repository_url}/{resource}/{pr.number}", "mergeable": pr.mergeable,
            "head_branch": pr.head_branch, "target_branch": pr.target_branch, "commit_ids": pr.commit_ids,
            "can_package": can_package, "package_status": package.status if package else None,
            "package_error": package.last_error if package else None,
            "links": repository_service.pull_links(db, pr.commit_ids), "gate": evaluate(db, pr, link), "synced_at": pr.synced_at, "last_error": pr.last_error}


def list_pulls(db, actor, rid=None):
    query = (db.query(ChangeRequest, RepositoryLink)
             .join(RepositoryLink, RepositoryLink.repository_id == ChangeRequest.repository_id)
             .filter(RepositoryLink.project_id.in_(visible_project_ids(db, actor))))
    if rid is not None:
        query = query.filter(ChangeRequest.repository_id == rid)
    return [describe(db, pr, link) for pr, link in query.order_by(ChangeRequest.synced_at.desc()).limit(100)]


def pull_diff(db, actor, pid):
    row = db.get(ChangeRequest, pid)
    if not row:
        raise HTTPException(404, "合并请求不存在")
    link = require_link(db, row.repository_id, actor)
    client = remote_for(db, link)
    if client.provider in {"gitlab", "github"}:
        current = client.pull(link.full_name, row.number)
        if _check_source(link, current) != (row.head_sha, row.head_branch, row.target_branch):
            raise HTTPException(409, "合并请求已更新，请先同步再查看差异")
    return {"diff_text": client.pull_diff(link.full_name, row.number)}


def act(db, actor, pid, sha, action):
    row = db.get(ChangeRequest, pid)
    if not row:
        raise HTTPException(404, "合并请求不存在")
    link = require_link(db, row.repository_id, actor, manage=action != "submit", lock=True)
    db.refresh(row, with_for_update=True)
    if action == "package":
        return retry_package(db, actor, link, row, sha)
    if row.state != "open" or row.head_sha != sha:
        raise HTTPException(409, "合并请求已变更，请同步后再操作")
    personal_merge = action == "merge" and db.get(DevopsRepository, row.repository_id).provider in {"gitlab", "github"}
    client = remote_for(db, link, actor=actor if personal_merge else None)
    current = client.pull(link.full_name, row.number)
    if current.get("state") != "open" or _check_source(link, current) != (sha, row.head_branch, row.target_branch):
        raise HTTPException(409, "远端合并请求已更新，请先同步")
    if action == "merge":
        gate = evaluate(db, row, link)
        if not gate["ready"]:
            raise HTTPException(409, "合并检查尚未通过，请先完成所有启用的检查")
        if current.get("draft") or current.get("mergeable") is not True:
            raise HTTPException(409, "远端暂不可合并，请检查分支保护和合并状态")
        merged = client.merge_pull(link.full_name, row.number, sha)
        if merged.get("number") != row.number or _check_source(link, merged) != (sha, row.head_branch, row.target_branch):
            raise HTTPException(409, "远端合并结果已变化，请同步核对")
        row = _snapshot(db, link, client, merged, trigger=True)
        record(db, link.project_id, row.repository_id, actor, "pull.merge", number=row.number, sha=row.merge_sha)
        db.commit()
        return describe(db, row, link)
    if action == "submit":
        pending = {}
        for commit in commit_checks(db, row):
            for ref in commit["links"]:
                if ref["status"] in {"unsubmitted", "rejected"}:
                    pending.setdefault((ref["object_type"], ref["object_id"]), []).append(commit["id"])
        if not pending:
            raise HTTPException(409, "没有待提审的关联提交，请在提交记录中检查工作项关联")
        for (kind, item_id), ids in pending.items():
            repository_service.submit_commits(db, actor, kind, item_id, ids)
    else:
        pipeline = pipeline_for(db, row.repository_id, row.target_branch)
        if not pipeline or not pipeline.enabled or not pipeline.verify_job_id or pipeline.target_branch != row.target_branch:
            raise HTTPException(409, "请先配置此目标分支的验证流水线")
        _enqueue(db, row, pipeline, db.get(DevopsCommit, row.commit_ids[-1]), "verify", retry=True)
    record(db, link.project_id, row.repository_id, actor, "pull." + action, number=row.number, sha=sha)
    db.commit()
    return describe(db, row, link)


def retry_package(db, actor, link, row, sha):
    pipeline = pipeline_for(db, row.repository_id, row.target_branch)
    previous = db.get(JenkinsRun, row.package_run_id) if row.package_run_id else None
    if (row.state != "merged" or row.merge_sha != sha or not pipeline or not pipeline.enabled
            or not pipeline.package_job_id or pipeline.target_branch != row.target_branch
            or (previous and previous.status not in RETRYABLE_PACKAGE_STATES)):
        raise HTTPException(409, "仅对此目标分支未打包或打包失败的合并请求执行重试")
    current = remote_for(db, link).pull(link.full_name, row.number)
    if (not current.get("merged") or current.get("merge_commit_sha") != sha
            or _check_source(link, current) != (row.head_sha, row.head_branch, row.target_branch)):
        raise HTTPException(409, "远端合并结果已变化，请检查实际合并提交")
    commit = db.query(DevopsCommit).filter_by(repository_id=row.repository_id, commit_sha=sha,
                                                deleted=0).one_or_none()
    if not commit:
        raise HTTPException(409, "没有可用的合并提交")
    _enqueue(db, row, pipeline, commit, "package", retry=True)
    record(db, link.project_id, row.repository_id, actor, "pull.package", number=row.number, sha=sha)
    db.commit()
    return describe(db, row, link)


def publish_gates():
    with SessionLocal() as db:
        ids = [row.id for row in db.query(ChangeRequest.id)
               .join(RepositoryPipeline, RepositoryPipeline.repository_id == ChangeRequest.repository_id)
               .filter(ChangeRequest.state == "open", RepositoryPipeline.publish_status.is_(True),
                       RepositoryPipeline.enabled.is_(True), ChangeRequest.target_branch == RepositoryPipeline.target_branch)]
    for pid in ids:
        with SessionLocal() as db:
            pr = db.query(ChangeRequest).filter_by(id=pid, state="open").with_for_update().first()
            if not pr:
                continue
            try:
                link = require_link(db, pr.repository_id, None)
                # GitLab and GitHub may be waiting for this status before allowing a merge.
                # Publish SDLC checks independently. The merge action still verifies both.
                provider = db.get(DevopsRepository, pr.repository_id).provider
                result = evaluate(db, pr, link, include_remote=provider not in {"gitlab", "github"})
                key = pr.head_sha + "/" + result["state"]
                already_sent = pr.published == key
                # A required status can unblock GitHub without another pull_request event.
                # Recheck for a bounded interval without posting the same status again.
                refresh = (provider == "github" and result["state"] == "success" and not pr.mergeable
                           and pr.synced_at > datetime.now() - timedelta(minutes=5))
                if already_sent and not refresh:
                    continue
                remote = remote_for(db, link)
                current = remote.pull(link.full_name, pr.number)
                if (current.get("state") != "open" or _check_source(link, current) !=
                        (pr.head_sha, pr.head_branch, pr.target_branch)):
                    raise HTTPException(409, "远端已变化，请同步后回写")
                if provider == "github":
                    pr.mergeable = current.get("mergeable") is True and not current.get("draft")
                    if not already_sent:
                        pr.synced_at = datetime.now()
                if not already_sent:
                    remote.publish_status(link.full_name, pr.head_sha, pr.target_branch, pr.head_branch, result["state"])
                pr.published, pr.last_error = key, None
            except HTTPException as exc:
                pr.last_error = exc.detail
            db.commit()
