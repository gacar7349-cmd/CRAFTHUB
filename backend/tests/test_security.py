from fastapi.testclient import TestClient

from backend.app.auth.models import AuditLog, User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.core.config import get_settings
from backend.app.core.audit import list_audit_events, serialize_audit_details
from backend.app.main import app


def test_security_center_is_admin_only() -> None:
    owner_password = "security-owner-password-123"
    member_password = "security-member-password-123"
    with TestClient(app) as owner_client, TestClient(app) as member_client:
        with SessionLocal() as db:
            owner = db.query(User).filter_by(email="security-owner@example.com").one_or_none()
            if not owner:
                owner = User(username="security-owner", email="security-owner@example.com", password_hash=hash_password(owner_password), role="OWNER", email_verified=True)
                db.add(owner)
            member = db.query(User).filter_by(email="security-member@example.com").one_or_none()
            if not member:
                member = User(username="security-member", email="security-member@example.com", password_hash=hash_password(member_password), role="MEMBER", email_verified=True)
                db.add(member)
            db.commit()
        assert owner_client.post("/api/v1/auth/login", json={"email": "security-owner@example.com", "password": owner_password}).status_code == 200
        assert owner_client.get("/api/v1/security/overview").status_code == 200
        checks = owner_client.get("/api/v1/security/checks")
        assert checks.status_code == 200
        assert "checks" in checks.json()
        assert member_client.post("/api/v1/auth/login", json={"email": "security-member@example.com", "password": member_password}).status_code == 200
        assert member_client.get("/api/v1/security/overview").status_code == 403


def test_security_headers_and_cross_origin_state_change_protection() -> None:
    with TestClient(app) as client:
        response = client.get("/health/live")
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"

        blocked = client.post("/api/v1/auth/logout", headers={"Origin": "https://attacker.example"})
        assert blocked.status_code == 403
        blocked_by_referer = client.post("/api/v1/auth/logout", headers={"Referer": "https://attacker.example/form"})
        assert blocked_by_referer.status_code == 403


def test_audit_details_redact_secrets_and_limit_size() -> None:
    serialized = serialize_audit_details({"token": "super-secret-token", "nested": {"password": "hidden-password"}, "note": "safe"})
    assert "super-secret-token" not in serialized
    assert "hidden-password" not in serialized
    assert "[REDACTED]" in serialized
    assert len(serialize_audit_details("x" * 5000)) == 4000


def test_audit_service_filters_categories_and_supports_cursor() -> None:
    with SessionLocal() as db:
        db.add_all([
            AuditLog(action="RUNTIME_WORKER_TEST_ONE", target_type="AuditTest", details="token=runtime-secret"),
            AuditLog(action="RUNTIME_WORKER_TEST_TWO", target_type="AuditTest", details="secret=hidden"),
        ])
        db.commit()
        first_page = list_audit_events(db, category="RUNTIME", target_type="AuditTest", limit=1)
        assert len(first_page) == 1
        assert first_page[0]["category"] == "RUNTIME"
        assert "runtime-secret" not in first_page[0]["details"]
        next_page = list_audit_events(db, category="RUNTIME", target_type="AuditTest", before_id=first_page[0]["id"], limit=1)
        assert len(next_page) == 1
        assert next_page[0]["id"] != first_page[0]["id"]


def test_disabling_user_revokes_existing_sessions() -> None:
    target_password = "status-session-target-password-123"
    target_email = "status-session-target@example.com"
    with SessionLocal() as db:
        target = db.query(User).filter_by(email=target_email).one_or_none()
        if not target:
            target = User(username="status-session-target", email=target_email, password_hash=hash_password(target_password), role="MEMBER", email_verified=True)
            db.add(target)
            db.commit()
        target_id = target.id

    with TestClient(app) as owner_client, TestClient(app) as target_client:
        settings = get_settings()
        assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
        assert target_client.post("/api/v1/auth/login", json={"email": target_email, "password": target_password}).status_code == 200
        changed = owner_client.patch(f"/api/v1/admin/users/{target_id}/status", json={"is_active": False})
        assert changed.status_code == 200
        assert target_client.get("/api/v1/auth/me").status_code == 401

        # Restore the fixture so later tests never inherit a disabled account.
        assert owner_client.patch(f"/api/v1/admin/users/{target_id}/status", json={"is_active": True}).status_code == 200
