from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from sqlalchemy.orm import Session

from app.core.auth_dependencies import get_current_user, require_system_admin
from app.db.session import get_db
from app.models.devops import DevopsGitPlatformConnection
from app.services import repository_service as service
from app.services import pull_service, repository_event_service
from app.views.repository_view import BranchCreate, PullCreate, PipelineSettings, HeadCheck
from app.services.gitea_client import GiteaClient
from app.views.repository_view import HookInstall, LinkCreate, LinkSettings, SyncCommits, WorkItemReference, WorkItemType


router = APIRouter()


@router.get("/capabilities")
def capabilities(actor=Depends(get_current_user)):
    return {"can_admin": actor.is_system_admin, "user_id": actor.id, "commit_link_options": True}


@router.get("/git-platforms/{connection_id}/repositories")
def discover(connection_id: int, page: int = Query(1, ge=1, le=10000),
             db: Session = Depends(get_db), _admin=Depends(require_system_admin)):
    return GiteaClient(db.get(DevopsGitPlatformConnection, connection_id)).repositories(page)


@router.get("/repository-links")
def links(project_id: int | None = None, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.list_links(db, actor, project_id)


@router.post("/repository-links", status_code=201)
def bind(data: LinkCreate, db: Session = Depends(get_db), actor=Depends(require_system_admin)):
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


@router.post("/commits/{commit_id}/fetch-diff")
def diff(commit_id: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.fetch_diff(db, actor, commit_id)


async def _body(request: Request):
    return await request.body()


@router.post("/repositories/{rid}/webhook")
def webhook(rid: int, payload: dict[str, Any], tasks: BackgroundTasks, body: bytes = Depends(_body), db: Session = Depends(get_db),
            x_gitea_event: str | None = Header(None), x_gitea_signature: str | None = Header(None),
            x_gitea_delivery: str | None = Header(None)):
    return repository_event_service.receive_event(db, rid, payload, body, x_gitea_signature, x_gitea_event,
                                                  x_gitea_delivery, tasks)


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


@router.post("/pulls/{pid}/submit")
def submit(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "submit")


@router.post("/pulls/{pid}/retry")
def retry(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "retry")


@router.post("/pulls/{pid}/package")
def retry_package(pid: int, data: HeadCheck, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return pull_service.act(db, actor, pid, data.head_sha, "package")
