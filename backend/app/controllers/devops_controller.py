from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.auth_dependencies import get_current_user, get_optional_current_user, require_system_admin
from app.controllers import delivery_controller, repository_controller
from app.services import repository_service
from app.views.repository_view import ReviewSelection
from app.db.session import get_db
from app.services import devops_service
from app.services import git_platform_service
from app.services import jenkins_service
from app.services.jenkins_client import JenkinsClient
from app.views.jenkins_view import (
    JenkinsConnectionCreate, JenkinsConnectionList, JenkinsConnectionRead, JenkinsConnectionUpdate,
    JenkinsJobLink, JenkinsJobSettings, JenkinsRunRead,
)
from app.services import work_item_review_service
from app.views.devops_view import (
    DevopsCommitDetail,
    DevopsCommitIngest,
    DevopsCommitRead,
    DevopsCommitSummary,
    DevopsGitPlatformConnectionCreate,
    DevopsGitPlatformConnectionRead,
    DevopsGitPlatformConnectionUpdate,
    DevopsJenkinsBuildCreate,
    DevopsJenkinsBuildRead,
    DevopsJenkinsJobRead,
    DevopsRepositoryCreate,
    DevopsRepositoryRead,
    DevopsRepositoryUpdate,
    DevopsReviewRequest,
    WorkItemReviewContextRead,
    WorkItemReviewDecisionRequest,
    WorkItemReviewRoundRead,
)

router = APIRouter()
router.include_router(repository_controller.router)
router.include_router(delivery_controller.router)


@router.get("/git-platforms", response_model=list[DevopsGitPlatformConnectionRead])
def list_git_platform_connections(
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return git_platform_service.list_connections(db)


@router.post("/git-platforms", response_model=DevopsGitPlatformConnectionRead, status_code=status.HTTP_201_CREATED)
def create_git_platform_connection(
    payload: DevopsGitPlatformConnectionCreate,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return git_platform_service.create_connection(db, payload)


@router.post("/git-platforms/{connection_id}/test", response_model=DevopsGitPlatformConnectionRead)
def test_git_platform_connection(
    connection_id: int,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return git_platform_service.test_connection(db, connection_id)


@router.put("/git-platforms/{connection_id}", response_model=DevopsGitPlatformConnectionRead)
def update_git_platform_connection(
    connection_id: int,
    payload: DevopsGitPlatformConnectionUpdate,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return git_platform_service.update_connection(db, connection_id, payload)


@router.delete("/git-platforms/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_git_platform_connection(
    connection_id: int,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    git_platform_service.delete_connection(db, connection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/repositories", response_model=list[DevopsRepositoryRead])
def list_repositories(db: Session = Depends(get_db), actor=Depends(get_optional_current_user)):
    return devops_service.list_repositories(db, actor)


@router.post("/repositories", response_model=DevopsRepositoryRead, status_code=status.HTTP_201_CREATED)
def create_repository(
    payload: DevopsRepositoryCreate,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return devops_service.create_repository(db, payload)


@router.put("/repositories/{repository_id}", response_model=DevopsRepositoryRead)
def update_repository(
    repository_id: int,
    payload: DevopsRepositoryUpdate,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return devops_service.update_repository(db, repository_id, payload)


@router.delete("/repositories/{repository_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(
    repository_id: int,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    devops_service.delete_repository(db, repository_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/jenkins-connections", response_model=JenkinsConnectionList)
def list_connections(db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return jenkins_service.list_connections(db, actor)


@router.post("/jenkins-connections", response_model=JenkinsConnectionRead, status_code=201)
def create_connection(payload: JenkinsConnectionCreate, db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    return jenkins_service.save_connection(db, payload)


@router.put("/jenkins-connections/{cid}", response_model=JenkinsConnectionRead)
def update_connection(cid: int, payload: JenkinsConnectionUpdate, db: Session = Depends(get_db),
                      _admin=Depends(require_system_admin)):
    return jenkins_service.save_connection(db, payload, cid)


@router.post("/jenkins-connections/{cid}/test", response_model=JenkinsConnectionRead)
def verify_connection(cid: int, db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    return jenkins_service.verify_connection(db, cid)


@router.get("/jenkins-connections/{cid}/jobs")
def remote_jobs(cid: int, db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    connection = jenkins_service.get_connection(db, cid, verified=True)
    return JenkinsClient(connection).list_jobs()


@router.delete("/jenkins-connections/{cid}", status_code=204)
def delete_connection(cid: int, db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    jenkins_service.delete_connection(db, cid)
    return Response(status_code=204)


@router.get("/jenkins-jobs", response_model=list[DevopsJenkinsJobRead])
def list_jenkins_jobs(db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return jenkins_service.list_jobs(db, actor)


@router.get("/jenkins-builds", response_model=list[DevopsJenkinsBuildRead])
def list_jenkins_builds(job_id: int | None = None, commit_sha: str | None = None, commit_id: int | None = None,
                        db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return jenkins_service.list_builds(db, actor, job_id, commit_sha, commit_id)


@router.post("/jenkins-builds", response_model=DevopsJenkinsBuildRead, status_code=status.HTTP_201_CREATED)
def create_jenkins_build(
    payload: DevopsJenkinsBuildCreate,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return devops_service.create_jenkins_build(db, payload)


@router.post("/jenkins/webhook", response_model=DevopsJenkinsBuildRead)
def jenkins_webhook(payload: dict[str, Any], db: Session = Depends(get_db)):
    return devops_service.ingest_jenkins_webhook(db, payload)


@router.post("/jenkins-jobs", response_model=DevopsJenkinsJobRead, status_code=status.HTTP_201_CREATED)
def create_jenkins_job(
    payload: JenkinsJobLink,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return jenkins_service.bind_job(db, payload)


@router.post("/jenkins-jobs/{job_id}/build", response_model=JenkinsRunRead, status_code=202)
def trigger_job(job_id: int, db: Session = Depends(get_db), actor=Depends(require_system_admin)):
    return jenkins_service.trigger_job(db, job_id, actor)


@router.post("/jenkins-jobs/{job_id}/sync")
def sync_job(job_id: int, db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    return jenkins_service.sync_job(db, job_id)


@router.put("/jenkins-jobs/{job_id}", response_model=DevopsJenkinsJobRead)
def update_jenkins_job(
    job_id: int,
    payload: JenkinsJobSettings,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return jenkins_service.update_job(db, job_id, payload)


@router.delete("/jenkins-jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_jenkins_job(
    job_id: int,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    devops_service.delete_jenkins_job(db, job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/commits", response_model=list[DevopsCommitSummary])
def list_commits(object_type: str | None = None, object_id: int | None = None,
                 db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return devops_service.list_commits(db, actor, object_type, object_id)


@router.get("/commits/{commit_id}", response_model=DevopsCommitDetail)
def get_commit_detail(commit_id: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return devops_service.get_commit_detail(db, commit_id, actor)


@router.post("/commits", response_model=DevopsCommitRead, status_code=status.HTTP_201_CREATED)
def ingest_commit(
    payload: DevopsCommitIngest,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    commit = devops_service.ingest_commit(db, payload)
    if commit.deleted:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该提交已从提交记录中清除")
    return commit


@router.post(
    "/gitlab/webhook",
    response_model=list[DevopsCommitRead],
    response_model_exclude={"__all__": {"reviewer_id", "review_time", "review_remark"}},
)
def gitlab_webhook(payload: dict[str, Any], db: Session = Depends(get_db), x_gitlab_token: str | None = Header(None),
                   actor=Depends(get_optional_current_user)):
    return devops_service.ingest_gitlab_webhook(db, payload, webhook_token=x_gitlab_token,
                                               admin=bool(actor and actor.is_system_admin))


async def _webhook_body(request: Request) -> bytes:
    return await request.body()


@router.post("/gitea/webhook")
def gitea_webhook(
    payload: dict[str, Any], db: Session = Depends(get_db), body: bytes = Depends(_webhook_body),
    x_gitea_signature: str | None = Header(None), x_gitea_event: str | None = Header(None),
):
    if x_gitea_event != "push":
        return {"accepted": 0}
    commits = devops_service.ingest_gitea_webhook(db, payload, body, x_gitea_signature)
    return {"accepted": len(commits)}


@router.get("/review-tasks")
def list_review_tasks(status_value: str | None = None, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return devops_service.list_review_tasks(db, status_value, actor)


@router.post("/commits/{commit_id}/reviewed", response_model=DevopsCommitRead)
def mark_commit_reviewed(
    commit_id: int,
    payload: DevopsReviewRequest,
    db: Session = Depends(get_db),
    _admin=Depends(require_system_admin),
):
    return devops_service.mark_commit_reviewed(db, commit_id, payload)


@router.get("/work-item-reviews", response_model=list[WorkItemReviewRoundRead])
def list_work_item_reviews(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return work_item_review_service.list_open_review_rounds(db, current_user.id)


def _review_db(db: Session = Depends(get_db)) -> Session:
    # Set this before authentication starts the request's transaction. Upon acquiring
    # a lock, see the other submitter's snapshot or the other reviewer's decision.
    if db.get_bind().dialect.name == "mysql":
        db.connection(execution_options={"isolation_level": "READ COMMITTED"})
    return db


@router.post("/work-item-reviews/{object_type}/{object_id}/submit", response_model=WorkItemReviewRoundRead)
def submit_work_item_review(
    object_type: str,
    object_id: int,
    selection: ReviewSelection | None = None,
    db: Session = Depends(_review_db),
    current_user=Depends(get_current_user),
):
    review_round = repository_service.submit_commits(
        db, current_user, object_type, object_id, selection.commit_ids if selection else None,
    )
    db.commit()
    db.refresh(review_round)
    return review_round


@router.get("/work-item-reviews/{object_type}/{object_id}/context", response_model=WorkItemReviewContextRead)
def get_work_item_review_context(
    object_type: str,
    object_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return work_item_review_service.get_review_context(db, object_type, object_id, current_user)


@router.post("/work-item-reviews/{review_round_id}/decision", response_model=WorkItemReviewRoundRead)
def decide_work_item_review(
    review_round_id: int,
    payload: WorkItemReviewDecisionRequest,
    db: Session = Depends(_review_db),
    current_user=Depends(get_current_user),
):
    return work_item_review_service.decide_review_round(
        db,
        review_round_id,
        payload.decision,
        payload.remark,
        current_user,
        **payload.model_dump(include={"expected_commit_id"}, exclude_unset=True),
    )
