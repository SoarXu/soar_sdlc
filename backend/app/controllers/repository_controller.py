from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth_dependencies import get_current_user, require_system_admin
from app.db.session import get_db
from app.services import git_account_service as accounts
from app.services import repository_service as service
from app.services import pull_service, repository_event_service
from app.views.repository_view import BranchCreate, PullCreate, MergePolicy, PipelineSettings, HeadCheck
from app.services import git_oauth
from app.views.repository_view import OAuthSettings, OAuthCallback
from app.views.repository_view import HookInstall, RemoteRepositoryCreate, LinkCreate, LinkSettings, SyncCommits, WorkItemReference, WorkItemType


router = APIRouter()


@router.get("/capabilities")
def capabilities(actor=Depends(get_current_user)):
    return {"can_admin": actor.is_system_admin, "user_id": actor.id, "commit_link_options": True}


@router.get("/git-platforms/{cid}/oauth")
def oauth_settings(cid: int, db: Session = Depends(get_db), admin=Depends(require_system_admin)):
    return git_oauth.settings(db, cid)


@router.put("/git-platforms/{cid}/oauth", status_code=204)
def configure_oauth(cid: int, data: OAuthSettings, db: Session = Depends(get_db), admin=Depends(require_system_admin)):
    git_oauth.configure(db, cid, data)


@router.delete("/git-platforms/{cid}/oauth", status_code=204)
def disable_oauth(cid: int, db: Session = Depends(get_db), admin=Depends(require_system_admin)):
    git_oauth.configure(db, cid, None)


@router.post("/git-accounts/{cid}/oauth/start")
def start_oauth(cid: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return git_oauth.begin(db, actor, cid)


@router.post("/git-accounts/{cid}/oauth/callback")
def finish_oauth(cid: int, data: OAuthCallback, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return git_oauth.finish(db, actor, cid, data)


@router.get("/git-accounts")
def my_accounts(db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return accounts.list_accounts(db, actor)


@router.post("/git-accounts/{cid}/verify")
def verify_account(cid: int, request: Request, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    if request.headers.get("content-length", "0") != "0" or request.headers.get("transfer-encoding"):
        raise HTTPException(422, "验证仅支持已绑定的 OAuth 账号")
    return accounts.verify(db, actor, cid)


@router.delete("/git-accounts/{cid}", status_code=204)
def unbind_account(cid: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    accounts.unbind(db, actor, cid)


@router.get("/git-platforms/{connection_id}/repositories")
def discover(connection_id: int, page: int = Query(1, ge=1, le=10000),
             db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return accounts.personal_client(db, actor, connection_id).repositories(page)


@router.get("/repository-links")
def links(project_id: int | None = None, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.list_links(db, actor, project_id)


@router.post("/repository-links/create", status_code=201)
def create_remote(data: RemoteRepositoryCreate, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.create_link(db, actor, data)


@router.post("/repository-links", status_code=201)
def bind(data: LinkCreate, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.create_link(db, actor, data)


@router.patch("/repository-links/{rid}")
def update(rid: int, data: LinkSettings, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.update_link(db, rid, actor, data)


@router.post("/repository-links/{rid}/install-hook")
def install(rid: int, data: HookInstall, db: Session = Depends(get_db), actor=Depends(require_system_admin)):
    return service.install_hook(db, rid, actor, data)


@router.post("/repository-links/{rid}/sync")
def sync(rid: int, data: SyncCommits, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.sync_commits(db, rid, actor, data)


@router.get("/repository-links/{rid}/github-actions/runs")
def github_actions_runs(rid: int, head_sha: str, page: int = Query(1, ge=1, le=10000),
                        db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.github_actions_runs(db, rid, actor, head_sha, page)


@router.post("/commits/{commit_id}/fetch-diff")
def diff(commit_id: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.fetch_diff(db, actor, commit_id)


async def _body(request: Request):
    return await request.body()


@router.post("/repositories/{rid}/webhook")
def webhook(rid: int, payload: dict[str, Any], tasks: BackgroundTasks, body: bytes = Depends(_body), db: Session = Depends(get_db),
            x_gitea_event: str | None = Header(None), x_gitea_signature: str | None = Header(None),
            x_gitea_delivery: str | None = Header(None), x_gitlab_event: str | None = Header(None),
            x_gitlab_token: str | None = Header(None), x_gitlab_webhook_uuid: str | None = Header(None),
            x_gitlab_event_uuid: str | None = Header(None), idempotency_key: str | None = Header(None),
            x_github_event: str | None = Header(None), x_github_delivery: str | None = Header(None),
            x_hub_signature_256: str | None = Header(None)):
    return repository_event_service.receive_event(db, rid, payload, body, x_gitea_signature, x_gitea_event,
                                                  x_gitea_delivery, tasks, gitlab_token=x_gitlab_token,
                                                  gitlab_event=x_gitlab_event,
                                                  gitlab_delivery=idempotency_key or x_gitlab_webhook_uuid or x_gitlab_event_uuid,
                                                  github_signature=x_hub_signature_256, github_event=x_github_event,
                                                  github_delivery=x_github_delivery)


@router.get("/repository-links/{rid}/events")
def events(rid: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return repository_event_service.events(db, actor, rid)


@router.post("/repository-links/{rid}/events/{event_id}/retry")
def retry_event(rid: int, event_id: int, tasks: BackgroundTasks, db: Session = Depends(get_db),
                actor=Depends(get_current_user)):
    return repository_event_service.retry_event(db, actor, rid, event_id, tasks)


@router.get("/commits/{commit_id}/link-options")
def commit_link_options(commit_id: int, object_type: WorkItemType, keyword: str = Query("", max_length=255),
                        page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
                        db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.commit_link_options(db, actor, commit_id, object_type, keyword, page, page_size)


@router.post("/commits/{commit_id}/links")
def link_commit(commit_id: int, data: WorkItemReference, db: Session = Depends(get_db),
                actor=Depends(get_current_user)):
    return service.edit_reference(db, actor, commit_id, data.object_type, data.object_id)


@router.delete("/commits/{commit_id}/links/{kind}/{item_id}")
def unlink_commit(commit_id: int, kind: str, item_id: int, db: Session = Depends(get_db),
                  actor=Depends(get_current_user)):
    return service.edit_reference(db, actor, commit_id, kind, item_id, remove=True)



@router.get("/repository-links/{rid}/branches")
def branches(rid: int, page: int = Query(1, ge=1, le=10000), db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.branches(db, rid, actor, page)


@router.post("/repository-links/{rid}/branches", status_code=201)
def create_branch(rid: int, data: BranchCreate, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.create_branch(db, rid, actor, data)


@router.put("/repository-links/{rid}/merge-policy")
def set_merge_policy(rid: int, data: MergePolicy, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.set_merge_policy(db, rid, actor, data)


@router.get("/pipelines")
def pipelines(db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.pipelines(db, actor)


@router.put("/repository-links/{rid}/pipeline")
def configure(rid: int, data: PipelineSettings, db: Session = Depends(get_db), actor=Depends(require_system_admin)):
    return pull_service.configure(db, rid, actor, data)


@router.post("/repository-links/{rid}/pulls", status_code=201)
def create_pull(rid: int, data: PullCreate, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.create_pull(db, rid, actor, data)


@router.post("/repository-links/{rid}/pulls/sync")
def sync_pulls(rid: int, page: int = Query(1, ge=1), db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.sync_pulls(db, rid, actor, page)


@router.get("/pulls")
def pulls(repository_id: int | None = None, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.list_pulls(db, actor, repository_id)


@router.get("/pulls/{pid}/diff")
def pull_diff(pid: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.pull_diff(db, actor, pid)


@router.post("/pulls/{pid}/submit")
def submit(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "submit")


@router.post("/pulls/{pid}/retry")
def retry(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "retry")


@router.post("/pulls/{pid}/package")
def retry_package(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "package")


@router.post("/pulls/{pid}/merge")
def merge(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "merge")
