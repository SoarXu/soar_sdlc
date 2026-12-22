"""Project-scoped delivery history. Never expose integration credentials or raw payloads."""
from collections import defaultdict

from sqlalchemy import and_, or_, tuple_
from sqlalchemy.orm import defer

from app.models.business_component import BusinessComponent
from app.models.delivery import DeliveryEnvironment, DeliveryRelease, Deployment
from app.models.devops import DevopsCommit, DevopsCommitLink, DevopsJenkinsBuild, DevopsJenkinsJob
from app.models.devops_integration import ChangeRequest, DeliveryAction, RepositoryLink, RepositoryPipeline
from app.models.iteration import Iteration, IterationProject
from app.models.jenkins import JenkinsBinding, JenkinsConnection, JenkinsRun
from app.models.test_run import TestRun
from app.models.user import User
from app.services.devops_service import _commit_summaries
from app.services.work_item_review_service import MODEL_BY_TYPE
from app.services.project_permission_service import can_execute_test_case, can_manage_project, can_view_audit
from app.services.repository_access import check_project
from app.services.workflow_state_query_service import is_terminal_state


def _through_pulls(pulls, items):
    # Integration commits have no direct work-item links. Match both repository
    # and SHA so identical commits in a different project cannot join this trace.
    keys = {(pr.repository_id, pr.merge_sha) for pr in pulls if pr.state == "merged" and pr.merge_sha
            and any((ref["object_type"], ref["object_id"]) in items for ref in pr.links)}
    return and_(DevopsCommit.is_merge_only.is_(True),
                tuple_(DevopsCommit.repository_id, DevopsCommit.commit_sha).in_(keys))


def _filter_versions(db, query, pulls, releases, iteration_id, component_id, pull_number):
    if pull_number:
        ids = set()
        for pr in pulls:
            if pr.number != pull_number:
                continue
            ids.update(pr.commit_ids)
            ids.update(c.id for c in db.query(DevopsCommit.id).filter_by(repository_id=pr.repository_id,
                                                                         commit_sha=pr.merge_sha))
        query = query.filter(DevopsCommit.id.in_(ids))
    if iteration_id is None and not component_id:
        return query
    selected = [r for r in releases if (not component_id or r.component_id == component_id)
                and (iteration_id is None or (r.iteration_id or 0) == iteration_id)]
    ids = {r.commit_id for r in selected}
    merges = {(r.repository_id, r.commit_sha) for r in selected}
    for pr in pulls:
        if pr.state == "merged" and (pr.repository_id, pr.merge_sha) in merges:
            ids.update(pr.commit_ids)
    if component_id:
        return query.filter(DevopsCommit.id.in_(ids))
    direct = []
    items = set()
    for kind, model in MODEL_BY_TYPE.items():
        condition = model.iteration_id.isnot(None) if iteration_id == 0 else model.iteration_id == iteration_id
        linked = (db.query(DevopsCommitLink.commit_id).join(model, model.id == DevopsCommitLink.object_id)
                  .filter(DevopsCommitLink.object_type == kind, condition, model.deleted == 0))
        direct.append(DevopsCommit.id.in_(linked))
        refs = {ref["object_id"] for pr in pulls for ref in pr.links if ref["object_type"] == kind}
        if refs:
            items.update((kind, key) for key, in db.query(model.id).filter(
                model.id.in_(refs), condition, model.deleted == 0))
    matches = or_(and_(DevopsCommit.is_merge_only.is_(False), or_(*direct)), _through_pulls(pulls, items))
    if iteration_id == 0:
        ids = {r.commit_id for r in releases if r.iteration_id}
        return query.filter(~matches, ~DevopsCommit.id.in_(ids))
    return query.filter(or_(DevopsCommit.id.in_(ids), matches))


def _trace(db, actor, repos, releases, page, object_type, object_id, keyword, iteration_id, component_id, pull_number):
    query = (db.query(DevopsCommit).options(defer(DevopsCommit.diff_text), defer(DevopsCommit.diff_json),
                                          defer(DevopsCommit.raw_payload))
             .filter(DevopsCommit.repository_id.in_(repos), DevopsCommit.deleted == 0))
    pulls = db.query(ChangeRequest).filter(ChangeRequest.repository_id.in_(repos)).order_by(ChangeRequest.id.desc()).all()
    query = _filter_versions(db, query, pulls, releases, iteration_id, component_id, pull_number)
    if object_type and object_id:
        linked = db.query(DevopsCommitLink.commit_id).filter_by(object_type=object_type, object_id=object_id)
        query = query.filter(or_(and_(DevopsCommit.is_merge_only.is_(False), DevopsCommit.id.in_(linked)),
                                 _through_pulls(pulls, {(object_type, object_id)})))
    if keyword:
        query = query.filter(or_(DevopsCommit.commit_sha.contains(keyword, autoescape=True),
                                 DevopsCommit.title.contains(keyword, autoescape=True),
                                 DevopsCommit.branch_name.contains(keyword, autoescape=True)))
    total = query.count()
    commits = query.order_by(DevopsCommit.id.desc()).offset((page - 1) * 50).limit(50).all()
    summaries = _commit_summaries(db, commits, actor)
    if not summaries:
        return [], total
    ids = {c.id for c in commits}
    sha_map = {(c.repository_id, c.commit_sha): c.id for c in commits}
    related = defaultdict(list)
    landed = defaultdict(set)
    for pr in pulls:
        source = set(pr.commit_ids) & ids
        merge = (pr.repository_id, pr.merge_sha)
        for cid in source:
            if pr.merge_sha:
                landed[cid].add(merge)
        if merge in sha_map:
            source.add(sha_map[merge])
        for cid in source:
            related[cid].append({"id": pr.id, "number": pr.number, "state": pr.state,
                                 "title": pr.title, "merge_sha": pr.merge_sha})
    by_commit = defaultdict(list)
    for release in releases:
        by_commit[release.commit_id].append(release.id)
        sha_map[(release.repository_id, release.commit_sha)] = release.commit_id
    for item in summaries:
        cid = item["id"]
        item["pulls"] = related[cid]
        commit_ids = {cid} | {sha_map.get(key) for key in landed[cid]}
        item["releases"] = sorted({v for k in commit_ids for v in by_commit.get(k, [])}, reverse=True)
    return summaries, total


def _choices(db, pid, repos, environments):
    pipelines = {p.repository_id: p for p in db.query(RepositoryPipeline).filter(
        RepositoryPipeline.enabled.is_(True), RepositoryPipeline.repository_id.in_(repos))}
    used = {env.job_id for env in environments}
    reserved = {j for p in pipelines.values() for j in (p.verify_job_id, p.package_job_id) if j}
    jobs = (db.query(DevopsJenkinsJob, JenkinsBinding)
            .join(JenkinsBinding, JenkinsBinding.job_id == DevopsJenkinsJob.id)
            .join(JenkinsConnection, JenkinsConnection.id == JenkinsBinding.connection_id)
            .filter(DevopsJenkinsJob.repository_id.in_(repos), DevopsJenkinsJob.deleted == 0,
                    DevopsJenkinsJob.enabled == 1, JenkinsBinding.project_id == pid,
                    JenkinsConnection.enabled == 1, JenkinsConnection.connection_status == "connected").all())
    available = [{"id": j.id, "name": j.job_name, "repository_id": j.repository_id} for j, b in jobs
                 if b.trigger_mode == "manual" and j.id not in used | reserved]
    sources = {j.id: j for j, _ in jobs if j.id not in used}
    packages = set(db.query(JenkinsRun.job_id, JenkinsRun.build_number, JenkinsRun.commit_id)
                   .join(ChangeRequest, ChangeRequest.package_run_id == JenkinsRun.id)
                   .filter(ChangeRequest.state == "merged", ChangeRequest.repository_id.in_(repos),
                           JenkinsRun.status == "success").all())
    candidates = []
    builds = (db.query(DevopsJenkinsBuild).join(DevopsCommit, DevopsCommit.id == DevopsJenkinsBuild.commit_id)
              .filter(DevopsJenkinsBuild.job_id.in_(sources), DevopsJenkinsBuild.status == "success",
                      DevopsCommit.deleted == 0, DevopsCommit.repository_id.in_(repos),
                      DevopsCommit.commit_sha == DevopsJenkinsBuild.commit_sha)
              .order_by(DevopsJenkinsBuild.id.desc()).limit(200))
    for build in builds:
        job = sources[build.job_id]
        rule = pipelines.get(job.repository_id)
        if rule and (job.id == rule.verify_job_id or (rule.package_job_id and (
                job.id != rule.package_job_id or (job.id, build.build_number, build.commit_id) not in packages))):
            continue
        data = build.raw_payload or {}
        if data.get("test_failed"):
            continue
        for artifact in data.get("artifacts", []):
            candidates.append({"build_id": build.id, "job_name": job.job_name, "build_number": build.build_number,
                               "repository_id": job.repository_id, "commit_sha": build.commit_sha,
                               "artifact": artifact["name"]})
    return available, candidates


def overview(db, actor, pid, page=1, object_type=None, object_id=None, keyword=None,
             iteration_id=None, component_id=None, pull_number=None):
    project = check_project(db, pid, actor, writable=False)
    writable = not is_terminal_state(project)
    can_manage = writable and can_manage_project(db, pid, actor)
    can_test = writable and can_execute_test_case(db, pid, actor)
    repos = dict(db.query(RepositoryLink.repository_id, RepositoryLink.full_name).filter_by(project_id=pid).all())
    environments = db.query(DeliveryEnvironment).filter_by(project_id=pid).order_by(DeliveryEnvironment.id).all()
    job_names = dict(db.query(DevopsJenkinsJob.id, DevopsJenkinsJob.job_name).filter(
        DevopsJenkinsJob.id.in_([e.job_id for e in environments])).all())
    releases = db.query(DeliveryRelease).filter_by(project_id=pid).order_by(DeliveryRelease.id.desc()).all()
    deployments = []
    rows = (db.query(Deployment, JenkinsRun, DevopsJenkinsJob)
            .join(JenkinsRun, JenkinsRun.id == Deployment.run_id)
            .join(DevopsJenkinsJob, DevopsJenkinsJob.id == JenkinsRun.job_id)
            .filter(Deployment.project_id == pid).order_by(Deployment.id.desc()))
    for row, run, job in rows:
        deployments.append({"id": row.id, "release_id": row.release_id, "environment_id": row.environment_id,
                            "status": row.status, "action": row.action, "create_time": row.create_time,
                            "finished_at": row.finished_at, "requested_by": row.requested_by, "reason": row.reason,
                            "previous_id": row.previous_id, "snapshot": row.snapshot, "job_name": job.job_name,
                            "queue_id": run.queue_id, "build_number": run.build_number, "last_error": run.last_error,
                            "build_url": f"{job.jenkins_url}{run.build_number}/" if run.build_number else None})
    trace, total = _trace(db, actor, repos, releases, page, object_type, object_id, keyword,
                          iteration_id, component_id, pull_number)
    components = db.query(BusinessComponent.id, BusinessComponent.name).filter_by(project_id=pid, enabled=True)
    jobs, artifacts = [], []
    if can_manage:
        active = [rid for (rid,) in db.query(RepositoryLink.repository_id).filter_by(project_id=pid, enabled=True)]
        jobs, artifacts = _choices(db, pid, active, environments)
    tests = (db.query(TestRun.id, TestRun.name, TestRun.iteration_id, TestRun.status, TestRun.actual_completed_at)
             .filter_by(project_id=pid, deleted=0).order_by(TestRun.id.desc()))
    iterations = (db.query(Iteration.id, Iteration.name).join(IterationProject, IterationProject.iteration_id == Iteration.id)
                  .filter(IterationProject.project_id == pid, Iteration.deleted == 0).order_by(Iteration.id.desc()))
    audit = []
    if can_view_audit(db, pid, actor):
        audit = db.query(DeliveryAction).filter_by(project_id=pid).order_by(DeliveryAction.id.desc()).limit(200).all()
    people = {a.actor_id for a in audit} | {d["requested_by"] for d in deployments}
    for r in releases:
        people.update((r.created_by, r.submitted_by, r.decision_by, (r.evidence or {}).get("confirmed_by")))
    users = dict(db.query(User.id, User.full_name).filter(User.id.in_(people - {None})).all())
    return {"project": {"id": pid, "name": project.name}, "read_only": not writable, "user_id": actor.id,
            "can_manage": can_manage, "can_test": can_test, "can_admin": writable and actor.is_system_admin,
            "repositories": repos, "users": users, "job_names": job_names, "environments": environments, "releases": releases,
            "deployments": deployments, "jobs": jobs, "artifacts": artifacts, "trace": trace, "trace_total": total,
            "audit": audit, "test_runs": [dict(t._mapping) for t in tests],
            "iterations": [dict(i._mapping) for i in iterations], "components": [dict(c._mapping) for c in components]}
