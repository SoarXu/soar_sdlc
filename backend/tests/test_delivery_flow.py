import hashlib
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.db.session import SessionLocal
from app.models.project import Project
from app.models.test_case import TestCase as Case
from app.models.test_run import TestRun as Run, TestRunCase as RunCase
from app.services.jenkins_service import process_jenkins_jobs
from test_configured_work_item_review_api import _configured_item, _headers
from test_jenkins_integration_api import connect, remote, JOB
from test_gitlab_integration import lab, link as gitlab_link, event as gitlab_event, commit as gitlab_commit
from test_github_integration import hub, link as github_link, event as github_event, commit as github_commit
from test_repository_integration import BASE, SHA, OUTSIDE, git_remote, repo_link, signed, push

ENVS = BASE + "/environments"
RELEASES = BASE + "/releases"
DEPLOYS = BASE + "/deployments"
PARAMS = ["ARTIFACT_URL", "ARTIFACT_SHA256", "SDLC_ENVIRONMENT", "SDLC_DEPLOYMENT_ID",
          "COMMIT_SHA", "SDLC_ACTION", "SDLC_VERSION"]


@pytest.fixture()
def delivery(client, git_remote, remote, request):
    item = _configured_item("task")
    pid = item["project_id"]
    with SessionLocal() as db:
        db.get(Project, pid).owner_id = item["reviewer_id"]
        db.commit()
    message = f"TASK-{item['id']} changes"
    provider = getattr(request, "param", "gitea")
    if provider == "github":
        github = request.getfixturevalue("hub")
        rid = github_link(client, github, item)
        github.commits[SHA] = github_commit(SHA, message)
        assert github_event(client, github, rid, ref="refs/heads/main").status_code == 200
    elif provider == "gitlab":
        gitlab = request.getfixturevalue("lab")
        rid = gitlab_link(client, gitlab, item)
        gitlab.commits[SHA] = gitlab_commit(SHA, message)
        assert gitlab_event(client, gitlab, rid, ref="refs/heads/main", after=SHA,
                            commits=[{"id": SHA}]).status_code == 200
    else:
        rid = repo_link(client, git_remote, item)
        assert signed(client, rid, push(SHA, message, "main")).status_code == 200
    cid = connect(client, remote)
    job_ids = {}
    for name in [JOB, "stage", "production"]:
        if name != JOB:
            remote.extra_jobs[name] = {"params": PARAMS, "builds": []}
        r = client.post(BASE + "/jenkins-jobs", json={"job_name": name, "project_id": pid,
                        "repository_id": rid, "connection_id": cid})
        assert r.status_code == 201, r.text
        job_ids[name] = r.json()["id"]
    remote.builds = [{"number": 31, "result": "SUCCESS",
                      "actions": [{"lastBuiltRevision": {"SHA1": SHA, "branch": [{"name": "origin/main"}]}}],
                      "artifacts": [{"relativePath": "output.zip"}]}]
    process_jenkins_jobs()
    build, = client.get(BASE + "/jenkins-builds").json()
    return SimpleNamespace(project_id=pid, repository_id=rid, jobs=job_ids, build=build, item=item,
                           approver=_headers(item["reviewer"]), member=_headers(item["developer"]),
                           overview=BASE + f"/delivery/{pid}", remote=remote)


def environment(client, context, name, kind):
    r = client.post(ENVS, json={"project_id": context.project_id, "name": name, "kind": kind,
                    "job_id": context.jobs[name]})
    assert r.status_code == 201, r.text
    return r.json()


def create_release(client, context, version):
    body = {"project_id": context.project_id, "build_id": context.build["id"], "version": version,
            "artifact": "output.zip", "notes": "pilot"}
    response = client.post(RELEASES, json=body)
    assert response.status_code == 201, response.text
    release = response.json()
    assert release["digest"] == hashlib.sha256(context.remote.artifact).hexdigest()
    assert client.post(RELEASES, json=body).status_code == 409
    return release


def passed_run(pid, *, stale=False):
    when = datetime.now() - timedelta(days=1 if stale else 0)
    with SessionLocal() as db:
        run = Run(project_id=pid, name="QA acceptance", status="finished", actual_completed_at=when)
        case = Case(project_id=pid, title="QA case", test_scopes=[])
        db.add_all([run, case])
        db.flush()
        db.add(RunCase(test_run_id=run.id, test_case_id=case.id, result="passed", execute_time=when))
        db.commit()
        return run.id


def complete(client, context, deployment, name, result="SUCCESS"):
    remote = context.remote
    queue = remote.next_queue
    count = len(remote.posts)
    process_jenkins_jobs()
    assert len(remote.posts) == count + 1
    path, params = remote.posts[-1]
    assert name + "/buildWithParameters" in path
    assert params["SDLC_DEPLOYMENT_ID"] == [str(deployment["id"])]
    assert params["ARTIFACT_URL"][0].endswith("/31/artifact/output.zip")
    remote.extra_jobs[name]["builds"].insert(0, {"number": queue, "queueId": queue, "result": result})
    process_jenkins_jobs()
    return client.get(context.overview).json()


def deploy(client, release, env):
    r = client.post(f"{RELEASES}/{release['id']}/deploy", json={"environment_id": env["id"]})
    assert r.status_code == 202, r.text
    return r.json()


def approve(client, context, release):
    path = f"{RELEASES}/{release['id']}"
    evidence = {"test_run_id": passed_run(context.project_id)}
    assert client.post(path + "/evidence", json=evidence, headers=context.member).status_code == 403
    assert client.post(path + "/evidence", json=evidence).status_code == 200
    assert client.post(path + "/submit").status_code == 200
    decision = {"decision": "approve", "remark": "ready"}
    assert client.post(path + "/decision", json=decision).status_code == 403
    response = client.post(path + "/decision", json=decision, headers=context.approver)
    assert response.status_code == 200, response.text
    return evidence["test_run_id"]


def test_deployment_requires_own_project_verified_build_and_dedicated_job(client, delivery):
    c = delivery
    assert client.get(c.overview, headers=OUTSIDE).status_code == 403
    assert client.get(c.overview, headers=c.member).status_code == 200
    data = {"project_id": c.project_id, "name": "invalid", "kind": "test", "job_id": c.jobs[JOB]}
    assert client.post(ENVS, json=data).status_code in (409, 422)
    assert client.post(ENVS, json=data, headers=c.member).status_code == 403
    env = environment(client, c, "production", "production")
    assert client.post(f"{BASE}/jenkins-jobs/{c.jobs['production']}/build").status_code == 409
    assert client.delete(f"{BASE}/jenkins-jobs/{c.jobs['production']}").status_code == 409
    r = create_release(client, c, "v1")
    path = f"{RELEASES}/{r['id']}"
    assert client.post(path + "/submit").status_code == 409
    assert client.post(path + "/deploy", json={"environment_id": env["id"]}).status_code == 409
    assert client.post(path + "/deploy", headers=c.member, json={"environment_id": env["id"]}).status_code == 403
    assert not c.remote.posts


def test_approval_invalidated_by_reopening_tests_or_artifact_change(client, delivery):
    c = delivery
    test = environment(client, c, "stage", "test")
    prod = environment(client, c, "production", "production")
    release = create_release(client, c, "v2")
    path = f"{RELEASES}/{release['id']}"
    attempt = deploy(client, release, test)
    assert client.post(path + "/deploy", json={"environment_id": test["id"]}).status_code == 409
    complete(client, c, attempt, "stage")
    stale = {"test_run_id": passed_run(c.project_id, stale=True)}
    assert client.post(path + "/evidence", json=stale).status_code == 409
    rid = approve(client, c, release)
    c.remote.artifact = b"other-content"
    assert client.post(path + "/deploy", json={"environment_id": prod["id"]}).status_code == 409
    c.remote.artifact = b"sample release"
    with SessionLocal() as db:
        db.get(Run, rid).status = "running"
        db.commit()
    assert client.post(path + "/deploy", json={"environment_id": prod["id"]}).status_code == 409
    assert len(c.remote.posts) == 1


@pytest.mark.parametrize("delivery", ["gitea", "gitlab", "github"], indirect=True)
def test_test_to_production_and_rollback_are_traceable_with_distinct_deployment_records(client, delivery):
    c = delivery
    test = environment(client, c, "stage", "test")
    prod = environment(client, c, "production", "production")
    for version in ("v1", "v2"):
        release = create_release(client, c, version)
        complete(client, c, deploy(client, release, test), "stage")
        approve(client, c, release)
        deployment = deploy(client, release, prod)
        view = complete(client, c, deployment, "production")
        assert view["deployments"][0]["status"] == "success"
        assert view["releases"][0]["status"] == "released"
    url = f"{DEPLOYS}/{deployment['id']}/rollback"
    assert client.post(url, headers=c.member, json={"reason": "revert"}).status_code == 403
    r = client.post(url, json={"reason": "revert"})
    assert r.status_code == 202, r.text
    rollback = r.json()
    assert rollback["id"] != deployment["id"] and rollback["release_id"] != release["id"]
    view = complete(client, c, rollback, "production")
    assert c.remote.posts[-1][1]["SDLC_VERSION"] == ["v1"]
    assert c.remote.posts[-1][1]["SDLC_ACTION"] == ["rollback"]
    assert len(view["deployments"]) == 5
    assert client.post(url, json={"reason": "stale"}).status_code == 409
    assert view["trace"][0]["commit_sha"] == SHA
    assert view["trace"][0]["links"][0]["object_id"] == c.item["id"]
    assert view["trace"][0]["releases"]
    assert view["audit"][0]["action"] == "deployment.success"


def test_unsuccessful_deployment_does_not_move_current_environment(client, delivery):
    c = delivery
    test = environment(client, c, "stage", "test")
    release = create_release(client, c, "v3")
    view = complete(client, c, deploy(client, release, test), "stage", result="FAILURE")
    assert view["environments"][0]["current_deployment_id"] is None
    assert view["deployments"][0]["status"] == "failure"
    assert client.post(f"{RELEASES}/{release['id']}/evidence",
                       json={"test_run_id": passed_run(c.project_id)}).status_code == 409


def test_approval_rejects_failed_or_unrelated_tests_and_requires_rejection_reason(client, delivery):
    c = delivery
    env = environment(client, c, "stage", "test")
    release = create_release(client, c, "v4")
    complete(client, c, deploy(client, release, env), "stage")
    path = f"{RELEASES}/{release['id']}"
    other = passed_run(_configured_item("task")["project_id"])
    assert client.post(path + "/evidence", json={"test_run_id": other}).status_code == 409
    failed = passed_run(c.project_id)
    with SessionLocal() as db:
        db.query(RunCase).filter_by(test_run_id=failed).one().result = "failed"
        db.commit()
    assert client.post(path + "/evidence", json={"test_run_id": failed}).status_code == 409
    proof = {"test_run_id": passed_run(c.project_id)}
    assert client.post(path + "/evidence", json=proof).json()["status"] == "verified"
    assert client.post(path + "/submit").status_code == 409
    environment(client, c, "production", "production")
    assert client.post(path + "/submit").status_code == 200
    assert client.post(path + "/decision", json={"decision": "reject"}, headers=c.approver).status_code == 409
    response = client.post(path + "/decision", json={"decision": "reject", "remark": "extra QA"}, headers=c.approver)
    assert response.json()["status"] == "rejected"
    assert client.post(path + "/submit").status_code == 200
    assert client.post(path + "/decision", json={"decision": "approve"}, headers=c.approver).status_code == 200
    data = client.get(c.overview, params={"object_type": "task", "object_id": c.item["id"]}).json()
    assert data["trace_total"] == 1 and data["releases"][0]["decision_by"] == c.item["reviewer_id"]
    assert client.get(c.overview, params={"keyword": "not-there"}).json()["trace_total"] == 0


def test_deployment_job_cannot_be_rebound_or_used_for_ci(client, delivery):
    c = delivery
    env = environment(client, c, "stage", "test")
    assert client.patch(f"{ENVS}/{env['id']}", json={"enabled": False}, headers=c.member).status_code == 403
    assert client.patch(f"{ENVS}/{env['id']}", json={"enabled": False}).status_code == 200
    path = f"{BASE}/repository-links/{c.repository_id}/pipeline"
    assert client.put(path, json={"verify_job_id": env["job_id"], "target_branch": "main"}).status_code == 409
    jobs = client.get(BASE + "/jenkins-jobs").json()
    job = next(j for j in jobs if j["id"] == env["job_id"])
    assert job["is_deployment"]
    assert client.put(f"{BASE}/jenkins-jobs/{job['id']}", json={"enabled": False}).status_code == 409
    cid = client.post(BASE + "/jenkins-connections", json={"name": "alias", "base_url": c.remote.url,
                      "username": "ci", "api_token": "test-only-api-token"}).json()["id"]
    assert client.post(f"{BASE}/jenkins-connections/{cid}/test").status_code == 200
    assert client.post(BASE + "/jenkins-jobs", json={"connection_id": cid, "job_name": "stage",
                       "project_id": c.project_id, "repository_id": c.repository_id}).status_code == 409


def test_deployment_lock_survives_ambiguous_post_and_explicit_reconciliation(client, delivery):
    c = delivery
    env = environment(client, c, "stage", "test")
    release = create_release(client, c, "v5")
    deployment = deploy(client, release, env)
    c.remote.skip_location = True
    process_jenkins_jobs()
    process_jenkins_jobs()
    assert len(c.remote.posts) == 1
    view = client.get(c.overview).json()
    assert view["deployments"][0]["status"] == "unknown"
    path = f"{DEPLOYS}/{deployment['id']}/reconcile"
    assert client.post(f"{RELEASES}/{release['id']}/deploy", json={"environment_id": env["id"]}).status_code == 409
    data = {"build_number": 98, "reason": "verified in Jenkins"}
    assert client.post(path, json=data, headers=c.member).status_code == 403
    builds = c.remote.extra_jobs["stage"]["builds"]
    builds.append({"number": 98, "result": "SUCCESS", "actions": []})
    assert client.post(path, json=data).status_code == 409
    params = c.remote.posts[0][1]
    builds[0]["actions"].append({"parameters": [{"name": name, "value": vals[0]} for name, vals in params.items()]})
    assert client.post(path, json=data).status_code == 200
    view = client.get(c.overview).json()
    assert view["environments"][0]["current_deployment_id"] == deployment["id"]
    assert view["deployments"][0]["status"] == "success"
    assert client.post(path, json=data).status_code == 409
    assert len(c.remote.posts) == 1


def test_test_evidence_is_locked_during_production_dispatch(client, delivery):
    c = delivery
    test = environment(client, c, "stage", "test")
    prod = environment(client, c, "production", "production")
    release = create_release(client, c, "v6")
    complete(client, c, deploy(client, release, test), "stage")
    test_id = approve(client, c, release)
    deploy(client, release, prod)
    path = f"{RELEASES}/{release['id']}"
    assert client.post(path + "/evidence", json={"test_run_id": test_id}).status_code == 409
    assert client.post(path + "/deploy", json={"environment_id": test["id"]}).status_code == 409
    c.remote.artifact = b"changed between queue and dispatch"
    process_jenkins_jobs()
    view = client.get(c.overview).json()
    assert view["deployments"][0]["status"] == "error"
    assert len(c.remote.posts) == 1 and view["environments"][1]["current_deployment_id"] is None


def test_trace_supports_project_iterations_pr_and_component_boundaries(client, delivery):
    from app.models.business_component import BusinessComponent
    from app.models.task import Task
    c = delivery
    unrelated = _configured_item("task")
    with SessionLocal() as db:
        iteration_id = db.get(Task, c.item["id"]).iteration_id
        component = BusinessComponent(project_id=c.project_id, name="Pilot deliveries")
        outside = BusinessComponent(project_id=unrelated["project_id"], name="Other")
        db.add_all([component, outside])
        db.commit()
        component_id, outside_id = component.id, outside.id
    data = {"project_id": c.project_id, "build_id": c.build["id"], "version": "v7",
            "artifact": "output.zip", "iteration_id": iteration_id, "component_id": outside_id}
    assert client.post(RELEASES, json=data).status_code == 409
    data["component_id"] = component_id
    release = client.post(RELEASES, json=data)
    assert release.status_code == 201, release.text
    assert release.json()["component_name"] == "Pilot deliveries"
    for query in ({"iteration_id": iteration_id}, {"component_id": component_id}, {"keyword": "TASK-"}):
        assert client.get(c.overview, params=query).json()["trace_total"] == 1
    for query in ({"iteration_id": 0}, {"component_id": outside_id}, {"pull_number": 50}):
        assert client.get(c.overview, params=query).json()["trace_total"] == 0
    assert client.get(c.overview).json()["components"] == [{"id": component_id, "name": "Pilot deliveries"}]
