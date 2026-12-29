from fastapi import HTTPException

from app.services import git_oauth
from app.models.devops import DevopsGitPlatformConnection, GitAccount, GitOAuthConfig, GitOAuthState
from app.services.git_client import platform_client


def oauth_accounts(db, actor):
    return db.query(GitAccount).filter(GitAccount.user_id == actor.id,
                                       GitAccount.token_encrypted.startswith(git_oauth.PREFIX))


def list_accounts(db, actor):
    rows = db.query(DevopsGitPlatformConnection).filter_by(deleted=0, enabled=1).all()
    accounts = {a.connection_id: a for a in oauth_accounts(db, actor)}
    configs = {c.id: c for c in db.query(GitOAuthConfig).all()}
    result = []
    for row in rows:
        account = accounts.get(row.id)
        result.append(dict(id=row.id, name=row.name, provider=row.provider, base_url=row.base_url,
                           enabled=row.enabled, connection_status=row.connection_status,
                           authenticated_username=account.username if account else None,
                           oauth_enabled=row.id in configs,
                           oauth_scope=configs[row.id].scope if row.id in configs else None,
                           oauth_bound=bool(account),
                           verified=bool(account and account.verified)))
    return result


def verify(db, actor, cid):
    platform = db.query(DevopsGitPlatformConnection).filter_by(id=cid, deleted=0, enabled=1).with_for_update().first()
    if not platform:
        raise HTTPException(404, "平台未启用或已删除")
    account = oauth_accounts(db, actor).filter_by(connection_id=cid).first()
    if not account:
        raise HTTPException(409, "请先通过 OAuth 授权绑定")
    try:
        username = git_oauth.profile(platform, git_oauth.access_token(db, account))
    except HTTPException:
        account.verified = False
        db.commit()
        raise
    account.verified = True
    account.username = username
    db.commit()
    return {"username": username}


def unbind(db, actor, cid):
    db.query(GitOAuthState).filter_by(user_id=actor.id, connection_id=cid).delete()
    db.query(GitAccount).filter_by(user_id=actor.id, connection_id=cid).delete()
    db.commit()


def personal_client(db, actor, cid):
    account = oauth_accounts(db, actor).filter_by(connection_id=cid).first()
    if not account or not account.verified:
        raise HTTPException(403, "请先在「我的 Git 账号」绑定并验证此平台的个人账号")
    bearer = git_oauth.access_token(db, account)
    return platform_client(db.get(DevopsGitPlatformConnection, cid), account=account, bearer=bearer)
