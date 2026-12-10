from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth.models import AuditLog, User, UserSession
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS, hash_password, hash_session_token, make_session, new_session_token
from backend.app.core.config import get_settings
from backend.app.db import SessionLocal
from backend.app.main import app


def test_new_sessions_have_a_fixed_five_hour_expiry() -> None:
    email = f"session-expiry-{uuid4().hex}@example.com"
    username = "session-expiry-" + uuid4().hex[:10]
    password = "session-expiry-password-123"
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
            db.add(user)
            db.commit()
            user_id = user.id
        response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200
        assert f"Max-Age={SESSION_MAX_AGE_SECONDS}" in response.headers["set-cookie"]

    with SessionLocal() as db:
        session = db.query(UserSession).filter(UserSession.user_id == user_id).one()
        expires_at = session.expires_at.replace(tzinfo=timezone.utc) if session.expires_at.tzinfo is None else session.expires_at
        remaining_seconds = (expires_at - datetime.now(timezone.utc)).total_seconds()
        assert 0 < remaining_seconds <= SESSION_MAX_AGE_SECONDS + 5


def test_old_thirty_day_session_is_rejected_by_hard_lifetime() -> None:
    email = f"old-session-{uuid4().hex}@example.com"
    username = "old-session-" + uuid4().hex[:10]
    raw_session = new_session_token()
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password("old-session-password-123"), role="MEMBER", email_verified=True)
            db.add(user)
            db.flush()
            now = datetime.now(timezone.utc)
            db.add(UserSession(user_id=user.id, token_hash=hash_session_token(raw_session), created_at=now - timedelta(hours=6), last_seen_at=now, expires_at=now + timedelta(days=30)))
            db.commit()
        client.cookies.set("crafthub_session", "v2." + raw_session)
        assert client.get("/api/v1/auth/me").status_code == 401


def test_sessions_can_be_listed_and_revoked_server_side() -> None:
    email = f"session-{uuid4().hex}@example.com"
    username = "session-" + uuid4().hex[:12]
    password = "session-password-123"
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
            db.add(user)
            db.commit()

        assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        cookie = client.cookies.get("crafthub_session")
        assert cookie and cookie.startswith("v2.")

        listed = client.get("/api/v1/auth/sessions")
        assert listed.status_code == 200
        current = next(item for item in listed.json() if item["current"])

        revoked = client.delete(f"/api/v1/auth/sessions/{current['id']}")
        assert revoked.status_code == 204
        assert client.get("/api/v1/auth/me").status_code == 401


def test_legacy_signed_session_cookie_remains_supported() -> None:
    email = f"legacy-session-{uuid4().hex}@example.com"
    username = "legacy-session-" + uuid4().hex[:10]
    with SessionLocal() as db:
        user = User(username=username, email=email, password_hash=hash_password("legacy-password-123"), role="MEMBER", email_verified=True)
        db.add(user)
        db.commit()
        user_id = user.id

    with TestClient(app) as client:
        client.cookies.set("crafthub_session", make_session(user_id))
        response = client.get("/api/v1/auth/me")
        assert response.status_code == 200
        assert response.json()["id"] == user_id


def test_other_sessions_can_be_revoked_without_killing_current_session() -> None:
    email = f"multi-session-{uuid4().hex}@example.com"
    username = "multi-session-" + uuid4().hex[:10]
    password = "multi-session-password-123"
    with SessionLocal() as db:
        user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
        db.add(user)
        db.commit()

    with TestClient(app) as first_client, TestClient(app) as second_client:
        assert first_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        assert second_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        response = second_client.post("/api/v1/auth/sessions/revoke-others")
        assert response.status_code == 200
        assert response.json()["revoked"] == 1
        assert first_client.get("/api/v1/auth/me").status_code == 401
        assert second_client.get("/api/v1/auth/me").status_code == 200


def test_owner_can_revoke_another_users_session() -> None:
    email = f"admin-session-target-{uuid4().hex}@example.com"
    username = "admin-session-target-" + uuid4().hex[:8]
    password = "admin-session-target-password-123"
    with TestClient(app) as owner_client:
        with SessionLocal() as db:
            target = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
            db.add(target)
            db.commit()
            target_id = target.id

        settings = get_settings()
        assert settings.owner_email and settings.owner_password
        assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
        with TestClient(app) as target_client:
            assert target_client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
            sessions = owner_client.get(f"/api/v1/admin/users/{target_id}/sessions")
            assert sessions.status_code == 200
            session_id = sessions.json()[0]["id"]
            assert owner_client.delete(f"/api/v1/admin/users/{target_id}/sessions/{session_id}").status_code == 204
            assert target_client.get("/api/v1/auth/me").status_code == 401


def test_authentication_events_are_audited_without_storing_secrets() -> None:
    email = f"audit-session-{uuid4().hex}@example.com"
    username = "audit-session-" + uuid4().hex[:8]
    password = "audit-session-password-123"
    with SessionLocal() as db:
        user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
        db.add(user)
        db.commit()
        user_id = user.id

    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-audit-password-123"}).status_code == 401
        assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        assert client.post("/api/v1/auth/logout").status_code == 200

    with SessionLocal() as db:
        actions = {row.action for row in db.query(AuditLog).filter(AuditLog.actor_id == user_id).all()}
        assert {"AUTH_LOGIN_SUCCESS", "AUTH_LOGOUT"}.issubset(actions)
        failed = db.query(AuditLog).filter(AuditLog.action == "AUTH_LOGIN_FAILED", AuditLog.target_id == str(user_id)).one()
        assert password not in (failed.details or "")
        assert "wrong-audit-password-123" not in (failed.details or "")


def test_password_change_keeps_current_session_and_revokes_others() -> None:
    email = f"password-change-{uuid4().hex}@example.com"
    username = "password-change-" + uuid4().hex[:8]
    old_password = "old-password-change-123"
    new_password = "new-password-change-456"
    with SessionLocal() as db:
        db.add(User(username=username, email=email, password_hash=hash_password(old_password), role="MEMBER", email_verified=True))
        db.commit()

    with TestClient(app) as current_client, TestClient(app) as other_client:
        assert current_client.post("/api/v1/auth/login", json={"email": email, "password": old_password}).status_code == 200
        assert other_client.post("/api/v1/auth/login", json={"email": email, "password": old_password}).status_code == 200
        changed = current_client.post("/api/v1/auth/password", json={"current_password": old_password, "new_password": new_password, "password_confirmation": new_password})
        assert changed.status_code == 200
        assert changed.json()["revoked_sessions"] == 1
        assert current_client.get("/api/v1/auth/me").status_code == 200
        assert other_client.get("/api/v1/auth/me").status_code == 401

    with TestClient(app) as login_client:
        assert login_client.post("/api/v1/auth/login", json={"email": email, "password": new_password}).status_code == 200
