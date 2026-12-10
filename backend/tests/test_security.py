from fastapi.testclient import TestClient

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app


def test_security_center_is_admin_only() -> None:
    owner_password = "security-owner-password-123"
    member_password = "security-member-password-123"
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

    with TestClient(app) as owner_client, TestClient(app) as member_client:
        assert owner_client.post("/api/v1/auth/login", json={"email": "security-owner@example.com", "password": owner_password}).status_code == 200
        assert owner_client.get("/api/v1/security/overview").status_code == 200
        checks = owner_client.get("/api/v1/security/checks")
        assert checks.status_code == 200
        assert "checks" in checks.json()
        assert member_client.post("/api/v1/auth/login", json={"email": "security-member@example.com", "password": member_password}).status_code == 200
        assert member_client.get("/api/v1/security/overview").status_code == 403
