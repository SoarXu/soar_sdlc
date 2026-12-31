from types import SimpleNamespace

import pytest

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.audit_log import AuditLog
from app.models.project_member import ProjectMember
from app.models.role import Role
from app.models.user import User
from app.services import ldap_sync_service
from test_ldap_sync_api import _configure
from test_ldap_sync_job import _entry, _ldap_user


def _save(user):
    with SessionLocal() as db:
        db.add(user)
        db.commit()
        db.refresh(user)
        db.expunge(user)
    return user


def _url(user):
    return f"/api/v1/users/{user.id}/cancel-ldap-sync"


def _headers(user):
    return {"Authorization": f"Bearer {create_access_token(user.username)}"}


def test_cancel_preserves_account_membership_and_audit_but_blocks_login_and_existing_access(client, monkeypatch):
    user = _save(_ldap_user())
    headers = _headers(user)
    with SessionLocal() as db:
        member = ProjectMember(user_id=user.id, project_id=123, role_id=db.query(Role).first().id)
        db.add(member)
        db.commit()
        member_id = member.id
    assert client.get("/api/v1/users", headers=headers).status_code == 200
    admin_id = client.get("/api/v1/devops/capabilities").json()["user_id"]
    monkeypatch.setattr("app.services.user_service.authenticate_ldap_user", lambda *a, **kw: pytest.fail("AD contacted"))

    response = client.post(_url(user))
    assert response.status_code == 204, response.text
    assert user.id not in {item["id"] for item in client.get("/api/v1/users").json()}
    assert client.get("/api/v1/users", headers=headers).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": user.username, "password": "test-only"}).status_code == 401
    assert client.post(_url(user)).status_code == 204

    with SessionLocal() as db:
        saved = db.get(User, user.id)
        assert saved.deleted == 0 and saved.is_active is False
        assert saved.ldap_sync_cancelled_at is not None
        assert saved.ldap_external_id == user.ldap_external_id and saved.auth_source == "ldap"
        assert db.get(ProjectMember, member_id).user_id == user.id
        log = db.query(AuditLog).filter_by(object_type="user", object_id=user.id, action="cancel_ldap_sync").one()
        assert log.actor_id == admin_id
        assert log.before_data["is_active"] and not log.after_data["is_active"]


def test_cancel_rejects_unauthorized_local_self_and_missing_accounts(client):
    user = _save(_ldap_user())
    actor = _save(_ldap_user(is_system_admin=True))
    local = _save(_ldap_user(auth_source="local", ldap_external_id=None, ldap_dn=None))
    assert client.post(_url(user), headers={"X-Test-No-Auth": "1"}).status_code == 401
    assert client.post(_url(user), headers=_headers(local)).status_code == 403
    assert client.post(_url(actor), headers=_headers(actor)).status_code == 409
    assert client.post(_url(local)).status_code == 409
    assert client.post("/api/v1/users/999999999/cancel-ldap-sync").status_code == 404
    with SessionLocal() as db:
        assert all(db.get(User, item.id).is_active for item in [user, actor, local])


def test_only_importing_selected_ad_user_resumes_the_same_account(client, monkeypatch):
    _configure(client)
    user = _save(_ldap_user())
    temporarily_disabled = _save(_ldap_user(is_active=False))
    entry = _entry(user)
    assert client.post(_url(user)).status_code == 204
    queried = []

    def lookup(_config, _password, external_id):
        queried.append(external_id)
        return entry if external_id == user.ldap_external_id else _entry(temporarily_disabled)

    monkeypatch.setattr(ldap_sync_service.ldap_client, "search_user_by_external_id", lookup)
    monkeypatch.setattr(ldap_sync_service.ldap_client, "search_users",
                        lambda *a, **kw: SimpleNamespace(items=[entry], next_cursor=None, total=1))
    page = client.get("/api/v1/admin/ldap/directory-users")
    directory_user = page.json()["items"][0]
    assert directory_user["sync_status"] == "unlinked"
    assert directory_user["matched_user"]["id"] == user.id
    assert client.post("/api/v1/admin/ldap/sync-bound-users").status_code == 200
    assert user.ldap_external_id not in queried
    assert temporarily_disabled.ldap_external_id in queried
    for action in ("update", "bind"):
        item = {"external_id": user.ldap_external_id, "decision": action}
        if action == "bind":
            item["user_id"] = temporarily_disabled.id
        result = client.post("/api/v1/admin/ldap/sync", json={"items": [item]})
        assert result.json()["items"][0]["status"] == "failed"
    with SessionLocal() as db:
        assert db.get(User, user.id).is_active is False
        assert db.get(User, user.id).full_name == user.full_name
        assert db.get(User, temporarily_disabled.id).is_active is True

    selection = {"items": [{"external_id": user.ldap_external_id, "decision": "create"}]}
    result = client.post("/api/v1/admin/ldap/sync", json=selection).json()
    assert result["summary"]["updated"] == 1 and result["summary"]["created"] == 0
    assert result["items"][0]["user_id"] == user.id
    assert client.get("/api/v1/admin/ldap/directory-users").json()["items"][0]["sync_status"] == "linked"
    assert user.id in {item["id"] for item in client.get("/api/v1/users").json()}
    with SessionLocal() as db:
        restored = db.query(User).filter_by(ldap_external_id=user.ldap_external_id).one()
        assert restored.id == user.id and restored.is_active
        assert restored.ldap_sync_cancelled_at is None and restored.ldap_last_synced_at is not None
        assert restored.full_name == entry["full_name"]
        assert db.query(AuditLog).filter_by(action="resume_ldap_sync", object_id=user.id).count() == 1
    queried.clear()
    assert client.post("/api/v1/admin/ldap/sync-bound-users").status_code == 200
    assert user.ldap_external_id in queried


@pytest.mark.parametrize("reason", ["ad_disabled", "identity_conflict"])
def test_failed_resync_keeps_original_account_disabled(client, monkeypatch, reason):
    _configure(client)
    user = _save(_ldap_user())
    assert client.post(_url(user)).status_code == 204
    entry = _entry(user, enabled=reason != "ad_disabled")
    if reason == "identity_conflict":
        other = _save(_ldap_user())
        entry["username"] = other.username
    with SessionLocal() as db:
        match = ldap_sync_service.match_directory_user(db, entry)
        assert match["sync_status"] == ("ad_disabled" if reason == "ad_disabled" else "unlinked")
    monkeypatch.setattr(ldap_sync_service.ldap_client, "search_user_by_external_id", lambda *_: entry)
    result = client.post("/api/v1/admin/ldap/sync", json={
        "items": [{"external_id": user.ldap_external_id, "decision": "create"}]
    })
    assert result.json()["summary"]["failed"] == 1
    with SessionLocal() as db:
        saved = db.get(User, user.id)
        assert not saved.is_active and saved.ldap_sync_cancelled_at is not None
        assert saved.username == user.username
        assert not db.query(AuditLog).filter_by(action="resume_ldap_sync", object_id=user.id).first()


@pytest.mark.parametrize("missing", [False, True])
def test_cancellation_during_directory_lookup_cannot_be_overwritten(client, monkeypatch, missing):
    _configure(client)
    user = _save(_ldap_user(is_active=False))

    def lookup(_config, _password, external_id):
        assert client.post(_url(user)).status_code == 204
        return None if missing else _entry(user)

    monkeypatch.setattr(ldap_sync_service.ldap_client, "search_user_by_external_id", lookup)
    with SessionLocal() as db:
        ldap_sync_service.sync_bound_users(db, None)
        saved = db.get(User, user.id)
        assert not saved.is_active and saved.ldap_sync_cancelled_at is not None
        assert saved.ldap_last_synced_at is None and saved.full_name == user.full_name
