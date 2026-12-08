from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

def test_private_project_is_owner_only_by_default() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            owner = db.query(User).filter_by(email="project-owner@example.com").one_or_none()
            guest = db.query(User).filter_by(email="project-guest@example.com").one_or_none()
            if not owner:
                owner = User(username="project-owner", email="project-owner@example.com", password_hash=hash_password("project-owner-password-123"), role="MEMBER", email_verified=True)
                guest = User(username="project-guest", email="project-guest@example.com", password_hash=hash_password("project-guest-password-123"), role="MEMBER", email_verified=True)
                db.add_all([owner, guest]); db.commit(); db.refresh(owner); db.refresh(guest)
            guest_id = guest.id
        assert client.post("/api/v1/auth/login", json={"email": "project-owner@example.com", "password": "project-owner-password-123"}).status_code == 200
        project = client.post("/api/v1/projects", json={"name": "Private Plugin", "description": "Internal", "visibility": "PRIVATE"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        assert client.post("/api/v1/auth/login", json={"email": "project-guest@example.com", "password": "project-guest-password-123"}).status_code == 200
        assert client.get(f"/api/v1/projects/{project_id}").status_code == 403
        assert client.get("/api/v1/projects").json() == []
