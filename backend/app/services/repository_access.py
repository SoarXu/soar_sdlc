"""Ownership and visibility shared by Git, CI and delivery."""
from fastapi import HTTPException
from sqlalchemy import or_

from app.models.devops import DevopsGitPlatformConnection, DevopsRepository
from app.models.devops_integration import DeliveryAction, RepositoryLink
from app.models.project import Project
from app.services.git_client import platform_client
from app.services.git_account_service import personal_client
from app.services.project_permission_service import (
    ensure_project_manage_permission, ensure_project_view_permission, visible_project_ids,
)
from app.services.workflow_state_query_service import is_terminal_state


def record(db, project_id, repository_id, actor, action, **details):
    db.add(DeliveryAction(project_id=project_id, repository_id=repository_id, actor_id=actor.id if actor else None,
                          action=action, details=details))


def check_project(db, project_id, actor=None, *, manage=False, writable=True):
    project = db.get(Project, project_id)
    if not project or project.deleted:
        raise HTTPException(404, "关联项目不存在")
    if actor is not None:
        check = ensure_project_manage_permission if manage else ensure_project_view_permission
        check(db, project_id, actor)
    if writable and is_terminal_state(project):
        raise HTTPException(409, "项目已结束，只能查看历史记录")
    return project


def find_link(db, rid, *, lock=False):
    if not rid:
        return None
    query = db.query(RepositoryLink).filter_by(repository_id=rid)
    if lock:
        query = query.with_for_update().populate_existing()
    return query.one_or_none()


def require_link(db, rid, actor, *, manage=False, active=True, lock=False):
    link = find_link(db, rid, lock=lock)
    if not link:
        raise HTTPException(404, "尚未接入该仓库")
    check_project(db, link.project_id, actor, manage=manage, writable=active or manage)
    if active:
        repo = db.get(DevopsRepository, rid)
        if not link.enabled or not repo or repo.deleted or not repo.enabled:
            raise HTTPException(409, "仓库接入已停用")
    return link


def remote_for(db, link, *, verify=True, actor=None):
    client = (personal_client(db, actor, link.connection_id) if actor is not None
              else platform_client(db.get(DevopsGitPlatformConnection, link.connection_id)))
    if client.provider != db.get(DevopsRepository, link.repository_id).provider:
        raise HTTPException(409, "仓库与 Git 平台类型不一致")
    if verify:
        remote = client.repository(link.remote_id)
        if remote["full_name"] != link.full_name:
            raise HTTPException(409, "远端仓库路径发生变化，请先刷新仓库信息")
    return client


def scope_repositories(db, query, column, actor):
    # Unbound repositories retain the existing visibility rules.
    scoped = query.outerjoin(RepositoryLink, RepositoryLink.repository_id == column)
    if actor is None:
        return scoped.filter(RepositoryLink.id.is_(None))
    return scoped.filter(or_(RepositoryLink.id.is_(None), RepositoryLink.project_id.in_(visible_project_ids(db, actor))))
