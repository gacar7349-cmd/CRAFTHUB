from fastapi.testclient import TestClient
from sqlalchemy import delete
from backend.app.auth.models import RegistrationRequest, User
from backend.app.auth.security import hash_password
from backend.app.core.config import get_settings
from backend.app.db import SessionLocal
from backend.app.main import app

def owner_login_payload() -> dict[str, str]:
    settings = get_settings()
    assert settings.owner_email and settings.owner_password
    return {"email": settings.owner_email, "password": settings.owner_password}

def test_registration_verification_and_admin_approval() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            settings = get_settings()
            db.execute(delete(RegistrationRequest)); db.execute(delete(User).where(User.email != settings.owner_email.lower())); db.commit()
        registered = client.post("/api/v1/auth/register", json={"username": "developer1", "email": "developer1@example.com", "password": "a-strong-password-123", "password_confirmation": "a-strong-password-123", "accept_terms": True})
        assert registered.status_code == 201
        with SessionLocal() as db:
            request = db.query(RegistrationRequest).filter_by(email="developer1@example.com").one(); token = request.verification_token
        assert client.get(f"/api/v1/auth/verify-email?token={token}").status_code == 200
        assert client.post("/api/v1/auth/login", json=owner_login_payload()).status_code == 200
        registrations = client.get("/api/v1/admin/registrations")
        request_id = next(item["id"] for item in registrations.json() if item["email"] == "developer1@example.com")
        assert client.post(f"/api/v1/admin/registrations/{request_id}/approve").status_code == 200
        assert client.post("/api/v1/auth/login", json={"email": "developer1@example.com", "password": "a-strong-password-123"}).status_code == 200

def test_roles_are_server_side_and_owner_controls_changes() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            member = db.query(User).filter_by(email="role-member@example.com").one_or_none()
            if not member:
                member = User(username="role-member", email="role-member@example.com", password_hash=hash_password("member-password-123"), role="MEMBER", email_verified=True); db.add(member); db.commit(); db.refresh(member)
            member_id = member.id
        assert client.post("/api/v1/auth/login", json=owner_login_payload()).status_code == 200
        changed = client.patch(f"/api/v1/admin/users/{member_id}/role", json={"role": "DEVELOPER"})
        assert changed.status_code == 200 and changed.json()["role"] == "DEVELOPER"
        assert client.post("/api/v1/auth/login", json={"email": "role-member@example.com", "password": "member-password-123"}).status_code == 200
        assert client.get("/api/v1/admin/users").status_code == 403
