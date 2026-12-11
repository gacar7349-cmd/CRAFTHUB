from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException
from starlette.requests import Request

from backend.app.auth.models import User
from backend.app.auth.security import hash_password, hash_session_token, new_session_token
from backend.app.db import SessionLocal
from backend.app.developer.center_models import RuntimeWorker, Workspace
from backend.app.main import app
from backend.app.core.config import get_settings
from backend.app.api.workspaces import active_v2_session, gateway_redirect_location, runtime_cookie_for_workspace, runtime_cookie_header, runtime_cookie_is_current, runtime_transition_allowed, validate_runtime_url
from backend.app.developer.center_models import WorkspaceStatus
from backend.app.auth.models import UserSession
from backend.app.workspaces.gateway import gateway_target, proxy_headers, websocket_headers
from backend.app.runtime.capabilities import get_runtime_capability


def test_developer_workspace_lifecycle_requires_manager_for_provisioning(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "workspace_runtime_provider", "gvisor")
    monkeypatch.setattr(settings, "workspace_runtime_worker_secret", "runtime-test-secret-012345678901234567890123")
    monkeypatch.setattr(settings, "workspace_runtime_gateway_origin", "https://ide.example.test")
    monkeypatch.setattr(settings, "workspace_runtime_gateway_ready", True)
    monkeypatch.setattr(settings, "workspace_runtime_isolation_attested", True)
    email = f"workspace-developer-{uuid4().hex}@example.com"
    username = "workspace-developer-" + uuid4().hex[:8]
    password = "workspace-developer-password-123"
    with TestClient(app) as developer_client:
        with SessionLocal() as db:
            developer = User(username=username, email=email, password_hash=hash_password(password), role="DEVELOPER", email_verified=True)
            db.add(developer)
            db.commit()

        assert developer_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        created = developer_client.post("/api/v1/workspaces", json={"name": "VS Code Demo", "profile": "REACT_TYPESCRIPT"})
        assert created.status_code == 201
        workspace_id = created.json()["id"]
        assert created.json()["status"] == "REQUESTED"
        assert developer_client.get("/api/v1/workspaces").json()[0]["id"] == workspace_id

        queued = developer_client.post(f"/api/v1/workspaces/{workspace_id}/transition", json={"status": "QUEUED"})
        assert queued.status_code == 200
        assert developer_client.post(f"/api/v1/workspaces/{workspace_id}/transition", json={"status": "PROVISIONING"}).status_code == 409

        with TestClient(app) as owner_client:
            assert settings.owner_email and settings.owner_password
            assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
            worker_id = "test-worker-1"
            challenge = owner_client.post("/api/v1/workspaces/runtime/handshake/challenge", json={"worker_id": worker_id, "provider": "gvisor"})
            assert challenge.status_code == 200
            challenge_payload = challenge.json()
            signature = hmac.new(
                settings.workspace_runtime_worker_secret.encode("utf-8"),
                f"{worker_id}|gvisor|{challenge_payload['nonce']}|{challenge_payload['timestamp']}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            verified = owner_client.post("/api/v1/workspaces/runtime/handshake/verify", json={**challenge_payload, "signature": signature})
            assert verified.status_code == 200
            assert owner_client.post("/api/v1/workspaces/runtime/handshake/verify", json={**challenge_payload, "signature": signature}).status_code == 401
            runtime_headers = {"x-crafthub-runtime-worker": worker_id, "x-crafthub-runtime-session": verified.json()["session_token"]}
            assert any(item["id"] == workspace_id for item in owner_client.get("/api/v1/workspaces").json())
            claimed = owner_client.post("/api/v1/workspaces/runtime/queue/claim", json={"max_items": 1, "lease_seconds": 300}, headers=runtime_headers)
            assert claimed.status_code == 200
            claim_payload = claimed.json()
            assert len(claim_payload["leases"]) == 1
            lease = claim_payload["leases"][0]
            assert lease["workspace_id"] == workspace_id
            assert lease["workspace"]["status"] == "PROVISIONING"
            assert owner_client.post(f"/api/v1/workspaces/{workspace_id}/transition", json={"status": "STARTING"}).status_code == 409
            runtime_starting = owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime", json={"provider": "gvisor", "status": "STARTING", "lease_token": lease["lease_token"]}, headers=runtime_headers)
            assert runtime_starting.status_code == 200
            assert owner_client.post(f"/api/v1/workspaces/{workspace_id}/transition", json={"status": "RUNNING"}).status_code == 409
            runtime = owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime", json={"provider": "gvisor", "status": "RUNNING", "lease_token": lease["lease_token"], "workspace_url": "https://workspace-1/ide"}, headers=runtime_headers)
            assert runtime.status_code == 200
            workspace_view = owner_client.get(f"/api/v1/workspaces/{workspace_id}").json()
            assert workspace_view["status"] == "RUNNING"
            assert "workspace_url" not in workspace_view
            assert workspace_view["gateway_ready"] is True
            assert workspace_view["gateway_path"] == f"/workspace-gateway/{workspace_id}"
            assert owner_client.get(f"/workspace-gateway/{workspace_id}").status_code == 401
            blocked_ssrf = owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime", json={"provider": "gvisor", "status": "RUNNING", "lease_token": lease["lease_token"], "workspace_url": "https://example.com/ide"}, headers=runtime_headers)
            assert blocked_ssrf.status_code == 422
            heartbeat = owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime/heartbeat", json={"provider": "gvisor", "lease_token": lease["lease_token"]}, headers=runtime_headers)
            assert heartbeat.status_code == 200
            assert owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime/heartbeat", json={"provider": "gvisor", "lease_token": lease["lease_token"]}, headers={**runtime_headers, "x-crafthub-runtime-session": "invalid"}).status_code == 401
            with SessionLocal() as db:
                workspace = db.get(Workspace, workspace_id)
                workspace.last_activity_at = datetime.now(timezone.utc) - timedelta(hours=2)
                db.commit()
            reconcile = owner_client.post("/api/v1/workspaces/runtime/reconcile", json={"idle_after_minutes": 30}, headers=runtime_headers)
            assert reconcile.status_code == 200
            assert workspace_id in reconcile.json()["suspending"]
            assert owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime", json={"provider": "gvisor", "status": "RUNNING", "lease_token": lease["lease_token"], "workspace_url": "https://workspace-1/ide"}, headers=runtime_headers).status_code == 200
            with SessionLocal() as db:
                worker = db.query(RuntimeWorker).filter_by(worker_id=worker_id).one()
                worker.session_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                db.commit()
            assert owner_client.post(f"/api/v1/workspaces/{workspace_id}/runtime/heartbeat", json={"provider": "gvisor", "lease_token": lease["lease_token"]}, headers=runtime_headers).status_code == 401
            with SessionLocal() as db:
                worker = db.query(RuntimeWorker).filter_by(worker_id=worker_id).one()
                worker.revoked_at = datetime.now(timezone.utc)
                db.commit()
            assert owner_client.post("/api/v1/workspaces/runtime/handshake/challenge", json={"worker_id": worker_id, "provider": "gvisor"}).status_code == 403

        headers = {"Origin": "http://localhost:5173"}
        issued = developer_client.post(f"/api/v1/workspaces/{workspace_id}/access-token", headers=headers)
        assert issued.status_code == 200
        token = issued.json()["token"]
        validated = developer_client.post("/api/v1/workspaces/gateway/validate", json={"token": token}, headers=headers)
        assert validated.status_code == 200
        assert validated.json()["gateway_path"] == f"/workspace-gateway/{workspace_id}"
        assert "workspace_url" not in validated.json()
        assert developer_client.delete(f"/api/v1/workspaces/{workspace_id}/access-grants/{issued.json()['grant_id']}").status_code == 204
        assert developer_client.post("/api/v1/workspaces/gateway/validate", json={"token": token}, headers=headers).status_code == 401


def test_runtime_capability_is_explicitly_disabled_without_provider() -> None:
    with TestClient(app) as owner_client:
        settings = get_settings()
        assert settings.owner_email and settings.owner_password
        assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
        capability = owner_client.get("/api/v1/workspaces/runtime/capability")
        assert capability.status_code == 200
        payload = capability.json()
        assert payload["provider"] == "disabled"
        assert payload["configured"] is False
        assert payload["ready"] is False
        assert "konfiguriert" in payload["reason"]


def test_runtime_capability_rejects_unimplemented_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "workspace_runtime_provider", "kata")
    monkeypatch.setattr(settings, "workspace_runtime_gateway_origin", "https://ide.example.test")
    monkeypatch.setattr(settings, "workspace_runtime_gateway_ready", True)
    monkeypatch.setattr(settings, "workspace_runtime_isolation_attested", True)
    capability = get_runtime_capability(settings, worker_verified=True)
    assert capability.ready is False
    assert "noch nicht" in capability.reason


def test_runtime_redirect_is_rewritten_to_gateway_path() -> None:
    workspace = Workspace(workspace_url="https://workspace-1/ide?tkn=runtime-secret-012345678901234567890123456789")
    assert gateway_redirect_location(42, workspace, "/") == "/workspace-gateway/42/"
    assert gateway_redirect_location(42, workspace, "/static/app.js?v=1") == "/workspace-gateway/42/static/app.js?v=1"
    assert gateway_redirect_location(42, workspace, "/workspace-gateway/42") == "/workspace-gateway/42/"


def test_runtime_callbacks_cannot_roll_back_workspace_lifecycle() -> None:
    assert runtime_transition_allowed(WorkspaceStatus.PROVISIONING, WorkspaceStatus.STARTING)
    assert runtime_transition_allowed(WorkspaceStatus.RUNNING, WorkspaceStatus.RUNNING)
    assert runtime_transition_allowed(WorkspaceStatus.RUNNING, WorkspaceStatus.FAILED)
    assert runtime_transition_allowed(WorkspaceStatus.RUNNING, WorkspaceStatus.STOPPED)
    assert not runtime_transition_allowed(WorkspaceStatus.RUNNING, WorkspaceStatus.STARTING)
    assert not runtime_transition_allowed(WorkspaceStatus.DELETED, WorkspaceStatus.STOPPED)


def test_only_openvscode_cookie_is_forwarded_to_runtime() -> None:
    headers = {"cookie": "crafthub_gateway_42=private; vscode-tkn=runtime; other=value"}
    assert runtime_cookie_header(headers) == "vscode-tkn=runtime"


def test_gateway_does_not_forward_crafthub_auth_headers_or_user_supplied_runtime_token() -> None:
    workspace = Workspace(workspace_url="https://workspace-1/ide?tkn=runtime-secret-012345678901234567890123456789")
    target = gateway_target(workspace, "", "file=main.py&tkn=attacker-token")
    headers = proxy_headers({"X-CraftHub-Runtime-Session": "forged", "X-Test": "kept"})

    assert "runtime-secret-012345678901234567890123456789" in target
    assert "attacker-token" not in target
    assert "x-crafthub-runtime-session" not in {key.lower() for key in headers}
    assert headers["X-Test"] == "kept"


def test_gateway_does_not_forward_client_forwarding_identity_headers() -> None:
    headers = proxy_headers({"X-Forwarded-Host": "attacker.example", "X-Real-IP": "10.0.0.7", "X-Test": "kept"})
    websocket = websocket_headers({"X-Forwarded-Proto": "https", "X-Forwarded-For": "10.0.0.7", "X-Test": "kept"})

    assert {key.lower() for key in headers} == {"x-test"}
    assert {key.lower() for key in websocket} == {"x-test"}


def test_runtime_url_rejects_private_ip_addresses() -> None:
    with pytest.raises(HTTPException) as error:
        validate_runtime_url("http://10.0.0.8:8080/?tkn=runtime-token-012345678901234567890123456789")
    assert error.value.status_code == 422


def test_stale_openvscode_cookie_is_not_treated_as_current() -> None:
    workspace = Workspace(workspace_url="https://workspace-1/ide?tkn=current-token-012345678901234567890123456789")
    assert runtime_cookie_is_current(workspace, {"cookie": "vscode-tkn=stale-token"}) is False
    assert runtime_cookie_is_current(workspace, {"cookie": "vscode-tkn=current-token-012345678901234567890123456789"}) is True
    assert runtime_cookie_for_workspace(workspace, {"cookie": "vscode-tkn=stale-token; vscode-tkn=current-token-012345678901234567890123456789"}) == "vscode-tkn=current-token-012345678901234567890123456789"


def test_workspace_access_rejects_legacy_thirty_day_session() -> None:
    email = f"workspace-old-session-{uuid4().hex}@example.com"
    raw_session = new_session_token()
    with SessionLocal() as db:
        user = User(username="workspace-old-session-" + uuid4().hex[:8], email=email, password_hash=hash_password("workspace-old-session-password-123"), role="DEVELOPER", email_verified=True)
        db.add(user)
        db.flush()
        now = datetime.now(timezone.utc)
        db.add(UserSession(user_id=user.id, token_hash=hash_session_token(raw_session), created_at=now - timedelta(hours=6), last_seen_at=now, expires_at=now + timedelta(days=30)))
        db.commit()
        scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"cookie", ("crafthub_session=v2." + raw_session).encode())], "query_string": b"", "server": ("testserver", 80), "client": ("testclient", 1234), "scheme": "http"}
        with pytest.raises(HTTPException) as error:
            active_v2_session(Request(scope), user, db)
        assert error.value.status_code == 401


def test_member_cannot_create_or_read_another_users_workspace() -> None:
    developer_email = f"workspace-owner-{uuid4().hex}@example.com"
    member_email = f"workspace-member-{uuid4().hex}@example.com"
    developer_password = "workspace-owner-password-123"
    member_password = "workspace-member-password-123"
    with TestClient(app) as client:
        with SessionLocal() as db:
            developer = User(username="workspace-owner-" + uuid4().hex[:8], email=developer_email, password_hash=hash_password(developer_password), role="DEVELOPER", email_verified=True)
            member = User(username="workspace-member-" + uuid4().hex[:8], email=member_email, password_hash=hash_password(member_password), role="MEMBER", email_verified=True)
            db.add_all([developer, member])
            db.commit()
        assert client.post("/api/v1/auth/login", json={"email": developer_email, "password": developer_password}).status_code == 200
        workspace = client.post("/api/v1/workspaces", json={"name": "Private Workspace"}).json()
        workspace_id = workspace["id"]
        client.post("/api/v1/auth/logout")
        assert client.post("/api/v1/auth/login", json={"email": member_email, "password": member_password}).status_code == 200
        assert client.post("/api/v1/workspaces", json={"name": "Not allowed"}).status_code == 403
        assert client.get(f"/api/v1/workspaces/{workspace_id}").status_code == 403


def test_stopped_workspace_can_be_queued_again() -> None:
    email = f"stopped-workspace-{uuid4().hex}@example.com"
    password = "stopped-workspace-password-123"
    with SessionLocal() as db:
        user = User(username="stopped-workspace-user-" + uuid4().hex[:8], email=email, password_hash=hash_password(password), role="DEVELOPER", email_verified=True)
        db.add(user)
        db.commit()
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        created = client.post("/api/v1/workspaces", json={"name": "Restartable Workspace", "profile": "FULL_STACK"})
        assert created.status_code == 201
        workspace_id = created.json()["id"]
        with SessionLocal() as db:
            workspace = db.get(Workspace, workspace_id)
            workspace.status = "STOPPED"
            db.commit()
        queued = client.post(f"/api/v1/workspaces/{workspace_id}/transition", json={"status": "QUEUED"})
        assert queued.status_code == 200
        assert queued.json()["status"] == "QUEUED"


def test_owner_can_manage_runtime_workers_without_exposing_secrets() -> None:
    settings = get_settings()
    worker_id = "admin-test-worker-" + uuid4().hex[:8]
    raw_session = new_session_token()
    with SessionLocal() as db:
        db.add(RuntimeWorker(
            worker_id=worker_id,
            provider="gvisor",
            session_token_hash=hash_session_token(raw_session),
            session_expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            verified_at=datetime.now(timezone.utc),
        ))
        db.commit()
    with TestClient(app) as owner_client:
        assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
        listed = owner_client.get("/api/v1/admin/runtime-workers")
        assert listed.status_code == 200
        item = next(item for item in listed.json() if item["worker_id"] == worker_id)
        assert item["status"] == "ACTIVE"
        assert "session_token_hash" not in item
        revoked = owner_client.post(f"/api/v1/admin/runtime-workers/{worker_id}/revoke")
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "REVOKED"
        restored = owner_client.post(f"/api/v1/admin/runtime-workers/{worker_id}/restore")
        assert restored.status_code == 200
        assert restored.json()["status"] == "INACTIVE"
