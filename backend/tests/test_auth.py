from datetime import date, datetime, timezone
from fastapi.testclient import TestClient
from uuid import uuid4
from sqlalchemy import delete
from backend.app.auth.models import RegistrationRequest, RegistrationStatus, User
from backend.app.auth.security import hash_password, new_token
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
            db.execute(delete(RegistrationRequest)); db.execute(delete(User).where(User.email != settings.owner_email)); db.commit()
        registered = client.post("/api/v1/auth/register", json={"username": "developer1", "email": "developer1@example.com", "password": "a-strong-password-123", "password_confirmation": "a-strong-password-123", "accept_terms": True, "accept_privacy": True, "accept_youth_safety": True, "birth_date": "1990-01-01"})
        assert registered.status_code == 201
        with SessionLocal() as db:
            request = db.query(RegistrationRequest).filter_by(email="developer1@example.com").one(); token = request.verification_token
        assert client.get(f"/api/v1/auth/verify-email?token={token}").status_code == 200
        assert client.post("/api/v1/auth/login", json=owner_login_payload()).status_code == 200
        registrations = client.get("/api/v1/admin/registrations")
        request_id = next(item["id"] for item in registrations.json() if item["email"] == "developer1@example.com")
        assert client.post(f"/api/v1/admin/registrations/{request_id}/approve").status_code == 200
        assert client.post("/api/v1/auth/login", json={"email": "developer1@example.com", "password": "a-strong-password-123"}).status_code == 200


def test_email_case_is_preserved_and_login_remains_case_insensitive() -> None:
    suffix = uuid4().hex[:8]
    username = "mixed-email-" + suffix
    original_email = f"MiXeD.Local-{suffix}@Example.COM"
    with TestClient(app) as client:
        registered = client.post("/api/v1/auth/register", json={"username": username, "email": original_email, "password": "a-strong-password-456", "password_confirmation": "a-strong-password-456", "accept_terms": True, "accept_privacy": True, "accept_youth_safety": True, "birth_date": "1990-01-01"})
        assert registered.status_code == 201
        with SessionLocal() as db:
            request = db.query(RegistrationRequest).filter_by(username=username).one()
            assert request.email == original_email
            token = request.verification_token
        assert client.get(f"/api/v1/auth/verify-email?token={token}").status_code == 200
        assert client.post("/api/v1/auth/login", json=owner_login_payload()).status_code == 200
        request_id = next(item["id"] for item in client.get("/api/v1/admin/registrations").json() if item["username"] == username)
        assert client.post(f"/api/v1/admin/registrations/{request_id}/approve").status_code == 200
        assert client.post("/api/v1/auth/login", json={"email": original_email.swapcase(), "password": "a-strong-password-456"}).status_code == 200


def test_registration_reuses_name_after_orphaned_approved_request() -> None:
    suffix = uuid4().hex[:8]
    username = "orphaned-user-" + suffix
    email = f"orphaned-{suffix}@example.com"
    with TestClient(app) as client:
        with SessionLocal() as db:
            db.add(RegistrationRequest(username=username, email=email, password_hash=hash_password("orphaned-password-123"), verification_token=new_token(), status=RegistrationStatus.APPROVED, email_verified=True, birth_date=date(1990, 1, 1), age_group="ADULT_18_PLUS", expires_at=datetime.now(timezone.utc)))
            db.commit()
        response = client.post("/api/v1/auth/register", json={"username": username, "email": email, "password": "new-orphaned-password-123", "password_confirmation": "new-orphaned-password-123", "accept_terms": True, "accept_privacy": True, "accept_youth_safety": True, "birth_date": "1990-01-01"})
        assert response.status_code == 201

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
