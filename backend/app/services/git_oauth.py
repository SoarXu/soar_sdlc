"""Server-side Git authorization code flow with PKCE."""
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, ProxyHandler, build_opener

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret, SecretConfigurationError
from app.models.devops import DevopsGitPlatformConnection, GitOAuthConfig, GitOAuthState, GitAccount
from app.services.git_platform_service import _encrypt_access_token
from app.services.git_client import validated_root, _NoRedirect
from app.services.github_client import github_urls


PREFIX = "oauth:"
PROVIDERS = {
    "gitea": ("/login/oauth/authorize", "/login/oauth/access_token", "/api/v1/user", "login"),
    "gitlab": ("/oauth/authorize", "/oauth/token", "/api/v4/user", "username"),
    "github": ("/login/oauth/authorize", "/login/oauth/access_token", "/user", "login"),
}


def _roots(platform):
    if platform.provider == "github":
        return github_urls(platform.base_url)
    root = validated_root(platform.base_url)
    return root, root


def _decrypt(value):
    try:
        return decrypt_secret(value)
    except (InvalidToken, SecretConfigurationError):
        raise HTTPException(409, "无法读取授权凭证，请联系管理员检查加密配置") from None


def _platform(db, cid, active=True):
    row = db.query(DevopsGitPlatformConnection).filter_by(id=cid, deleted=0).with_for_update().first()
    if not row or row.provider not in PROVIDERS or (active and not row.enabled):
        raise HTTPException(409, "请选择已启用的 Gitea、GitLab 或 GitHub 平台")
    _roots(row)
    return row


def settings(db, cid):
    _platform(db, cid, False)
    config = db.get(GitOAuthConfig, cid)
    if not config:
        return {"configured": False}
    return {"configured": True, "client_id": config.client_id, "redirect_uri": config.redirect_uri,
            "scope": config.scope}


def configure(db, cid, data):
    platform = _platform(db, cid, False)
    old = db.get(GitOAuthConfig, cid)
    if data:
        validated_root(data.redirect_uri)
        if urlsplit(data.redirect_uri).path != "/devops":
            raise HTTPException(422, "请使用当前 SDLC 站点的 /devops 回调地址")
        secret = data.client_secret.get_secret_value().strip() if data.client_secret else ""
        if not secret and (not old or old.client_id != data.client_id):
            raise HTTPException(422, "请填写 OAuth 应用密钥")
        config = old or GitOAuthConfig(id=cid)
        if secret:
            config.secret_encrypted = _encrypt_access_token(secret)
        config.client_id = data.client_id
        defaults = {"gitlab": "api", "github": "repo"}
        config.scope = data.scope if "scope" in data.model_fields_set else defaults.get(platform.provider, data.scope)
        config.redirect_uri = data.redirect_uri
        db.add(config)
    elif old:
        db.delete(old)
    db.query(GitOAuthState).filter_by(connection_id=cid).delete()
    db.query(GitAccount).filter(GitAccount.connection_id == cid,
                                GitAccount.token_encrypted.startswith(PREFIX)).delete(synchronize_session=False)
    db.commit()


def _digest(value):
    return hashlib.sha256(value.encode()).digest()


def begin(db, actor, cid):
    platform = _platform(db, cid)
    config = db.get(GitOAuthConfig, cid)
    if not config:
        raise HTTPException(409, "管理员尚未配置 OAuth 应用")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    now = int(time.time())
    db.query(GitOAuthState).filter(GitOAuthState.expires <= now).delete()
    db.query(GitOAuthState).filter_by(user_id=actor.id, connection_id=cid).delete()
    db.add(GitOAuthState(connection_id=cid, user_id=actor.id, expires=now + 600,
                         state_hash=_digest(state).hex(), verifier=_encrypt_access_token(verifier)))
    params = dict(client_id=config.client_id, redirect_uri=config.redirect_uri, state=state,
                  response_type="code", scope=config.scope, code_challenge_method="S256",
                  code_challenge=base64.urlsafe_b64encode(_digest(verifier)).decode().rstrip("="))
    url = _roots(platform)[1] + PROVIDERS[platform.provider][0] + "?" + urlencode(params)
    db.commit()
    return {"url": url}


def _request(request):
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=7) as response:
            result = json.loads(response.read(65536))
            if isinstance(result, dict) and not result.get("error"):
                return result
    except (OSError, ValueError):
        pass
    raise HTTPException(502, "Git 授权失败，请检查应用配置、授权范围或重新授权")


def _exchange(platform, config, **params):
    body = urlencode(dict(client_id=config.client_id, client_secret=_decrypt(config.secret_encrypted), **params))
    result = _request(Request(_roots(platform)[1] + PROVIDERS[platform.provider][1],
                              data=body.encode(), headers={"Accept": "application/json"}))
    token = result.get("access_token")
    refresh = result.get("refresh_token") or params.get("refresh_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(502, "Git 平台未返回有效授权凭证")
    lifetime = result.get("expires_in")
    # Standard GitHub OAuth Apps issue a token without an expiry or refresh token.
    if platform.provider == "github" and lifetime is None:
        return dict(access=token, refresh=None, expires=None)
    if type(lifetime) is not int or lifetime <= 0:
        raise HTTPException(502, "Git 平台未返回有效凭证期限")
    return dict(access=token, refresh=refresh, expires=int(time.time()) + lifetime)


def profile(platform, token):
    path, field = PROVIDERS[platform.provider][2:]
    result = _request(Request(_roots(platform)[0] + path,
                              headers={"Authorization": "Bearer " + token}))
    if not isinstance(result.get(field), str) or not result[field]:
        raise HTTPException(502, "无法确认 Git 平台用户身份")
    return result[field]


def finish(db, actor, cid, data):
    platform = _platform(db, cid)
    config = db.get(GitOAuthConfig, cid)
    pending = db.query(GitOAuthState).filter_by(connection_id=cid, user_id=actor.id,
                                                state_hash=_digest(data.state).hex()).with_for_update().first()
    if not config or not pending or pending.expires <= time.time():
        raise HTTPException(400, "授权请求无效或已过期，请重新发起授权")
    try:
        tokens = _exchange(platform, config, grant_type="authorization_code", code=data.code.get_secret_value(),
                           redirect_uri=config.redirect_uri, code_verifier=_decrypt(pending.verifier))
        username = profile(platform, tokens["access"])
    except HTTPException:
        db.delete(pending)
        db.commit()
        raise
    account = db.query(GitAccount).filter_by(user_id=actor.id, connection_id=cid).first()
    account = account or GitAccount(user_id=actor.id, connection_id=cid)
    account.username = username
    account.verified = True
    account.token_encrypted = PREFIX + _encrypt_access_token(json.dumps(tokens))
    db.add(account)
    db.delete(pending)
    db.commit()
    return {"username": username}


def access_token(db, account):
    tokens = json.loads(_decrypt(account.token_encrypted[len(PREFIX):]))
    if tokens["expires"] is None or tokens["expires"] > time.time() + 60:
        return tokens["access"]
    # Persist rotated credentials independently, even when the calling Git operation rolls back.
    with Session(db.get_bind()) as session, session.begin():
        current = session.query(GitAccount).filter_by(id=account.id).with_for_update().first()
        if not current or not current.token_encrypted.startswith(PREFIX):
            raise HTTPException(409, "账号已变更，请重新操作")
        tokens = json.loads(_decrypt(current.token_encrypted[len(PREFIX):]))
        if tokens["expires"] is not None and tokens["expires"] <= time.time() + 60:
            config = session.get(GitOAuthConfig, current.connection_id)
            platform = session.get(DevopsGitPlatformConnection, current.connection_id)
            if not config or not tokens["refresh"] or not platform.enabled or platform.deleted:
                raise HTTPException(409, "授权已失效，请重新授权")
            tokens = _exchange(platform, config, grant_type="refresh_token", refresh_token=tokens["refresh"])
            current.token_encrypted = PREFIX + _encrypt_access_token(json.dumps(tokens))
        return tokens["access"]
