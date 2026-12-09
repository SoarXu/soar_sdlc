from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe

import pytest
from jose import jwt

from app.core.config import settings
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.user import User


SECRET = "mcp-test-external-signing-key-32-bytes"
ISSUER = "local-gateway-test"
AUDIENCE = "local-mcp-test"
CLIENT_SECRET = token_urlsafe(32)
AUTH_PATH = "/api/v1/internal/mcp/token-exchange"


@pytest.fixture
def gateway_identity(monkeypatch):
    monkeypatch.setattr(settings, "mcp_external_jwt_secret", SECRET)
    monkeypatch.setattr(settings, "mcp_external_jwt_issuer", ISSUER)
    monkeypatch.setattr(settings, "mcp_external_jwt_audience", AUDIENCE)
    monkeypatch.setattr(settings, "mcp_client_secret", CLIENT_SECRET)
    with SessionLocal() as db:
        user = db.query(User).filter_by(username="bob").one()
        previous_employee_no = user.employee_no
        user.employee_no = "TEST-MCP-BOB"
        db.commit()
    try:
        yield
    finally:
        with SessionLocal() as db:
            user = db.query(User).filter_by(username="bob").one()
            user.employee_no = previous_employee_no
            db.commit()


def gateway_headers(secret=SECRET, **claims):
    token = jwt.encode({
        "iss": ISSUER,
        "aud": AUDIENCE,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=2),
        "workid": "TEST-MCP-BOB",
        "role": "admin",
        **claims,
    }, secret, algorithm="HS256")
    return {
        "Authorization": f"Bearer {token}",
        "X-SDLC-MCP-Client-Secret": CLIENT_SECRET,
    }


def test_gateway_jwt_authenticates_and_uses_sdlc_project_permissions(client, gateway_identity):
    headers = gateway_headers(sub="other-user")
    native = {"Authorization": f"Bearer {create_access_token('bob')}"}
    owned = client.post("/api/v1/projects", json={"name": "Gateway allowed project"}, headers=native)
    denied = client.post("/api/v1/projects", json={"name": "Gateway denied project"})
    assert owned.status_code == denied.status_code == 200
    visible_id, denied_id = owned.json()["id"], denied.json()["id"]

    exchanged = client.post(AUTH_PATH, headers=headers)
    assert exchanged.status_code == 200
    assert exchanged.headers["Cache-Control"] == "no-store"
    native_claims = jwt.decode(exchanged.json()["access_token"], settings.secret_key, algorithms=["HS256"])
    gateway_claims = jwt.get_unverified_claims(headers["Authorization"].removeprefix("Bearer "))
    assert native_claims["sub"] == "bob"
    assert native_claims["exp"] <= gateway_claims["exp"]
    assert 0 < exchanged.json()["expires_in"] <= 120
    native = {"Authorization": f"Bearer {exchanged.json()['access_token']}"}
    projects = client.get("/api/v1/projects", headers=native)
    assert projects.status_code == 200
    assert projects.json() == client.get("/api/v1/projects", headers={"Authorization": f"Bearer {create_access_token('bob')}"}).json()
    assert visible_id in {project["id"] for project in projects.json()}
    assert denied_id not in {project["id"] for project in projects.json()}
    assert client.get(f"/api/v1/projects/{visible_id}", headers=native).status_code == 200
    assert client.get(f"/api/v1/projects/{denied_id}", headers=native).status_code == 403
    assert client.get(f"/api/v1/projects/{visible_id}/members", headers=native).status_code == 200
    assert client.get("/api/v1/projects", headers=headers).status_code == 401


def test_gateway_exchange_caps_lifetime_and_requires_mcp_client_secret(client, gateway_identity):
    headers = gateway_headers(exp=datetime.now(timezone.utc) + timedelta(hours=1))
    assert client.post(AUTH_PATH, headers={**headers, "X-SDLC-MCP-Client-Secret": "wrong"}).status_code == 401
    response = client.post(AUTH_PATH, headers=headers)
    assert response.status_code == 200
    token = response.json()
    assert token["expires_in"] == 300
    payload = jwt.decode(token["access_token"], settings.secret_key, algorithms=["HS256"])
    assert 0 < payload["exp"] - datetime.now(timezone.utc).timestamp() <= 300


@pytest.mark.parametrize("claims", [
    {"iss": "untrusted"}, {"aud": "other-service"}, {"exp": 1}, {"exp": None},
    {"workid": ""}, {"secret": "different-signing-key"},
])
def test_gateway_jwt_rejects_invalid_claims_and_signature(client, gateway_identity, claims):
    headers = gateway_headers(**claims)
    assert client.post(AUTH_PATH, headers=headers).status_code == 401
    assert client.get("/api/v1/projects", headers=headers).status_code == 401


def test_gateway_jwt_rejects_unmapped_and_disabled_users(client, gateway_identity):
    assert client.post(AUTH_PATH, headers=gateway_headers(workid="UNMAPPED")).status_code == 403
    with SessionLocal() as db:
        user = db.query(User).filter_by(username="bob").one()
        user.is_active = False
        db.commit()
        try:
            assert client.post(AUTH_PATH, headers=gateway_headers()).status_code == 403
        finally:
            user.is_active = True
            db.commit()


def test_gateway_auth_is_disabled_without_configuration(client, monkeypatch):
    monkeypatch.setattr(settings, "mcp_external_jwt_secret", "")
    monkeypatch.setattr(settings, "mcp_external_jwt_issuer", "")
    monkeypatch.setattr(settings, "mcp_external_jwt_audience", "")
    monkeypatch.setattr(settings, "mcp_client_secret", "")
    assert client.post(AUTH_PATH, headers=gateway_headers()).status_code == 404
    assert client.get("/api/v1/projects", headers=gateway_headers()).status_code == 401
