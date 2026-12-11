from io import BytesIO
from uuid import uuid4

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


def test_non_member_cannot_attach_own_file_to_private_project() -> None:
    suffix = uuid4().hex[:8]
    owner_email = f"project-file-owner-{suffix}@example.com"
    outsider_email = f"project-file-outsider-{suffix}@example.com"
    owner_password = "project-file-owner-password-123"
    outsider_password = "project-file-outsider-password-123"
    with TestClient(app) as client:
        with SessionLocal() as db:
            owner = User(username="project-file-owner-" + suffix, email=owner_email, password_hash=hash_password(owner_password), role="MEMBER", email_verified=True)
            outsider = User(username="project-file-outsider-" + suffix, email=outsider_email, password_hash=hash_password(outsider_password), role="MEMBER", email_verified=True)
            db.add_all([owner, outsider])
            db.commit()
        assert client.post("/api/v1/auth/login", json={"email": owner_email, "password": owner_password}).status_code == 200
        project = client.post("/api/v1/projects", json={"name": "Private File Project " + suffix, "visibility": "PRIVATE"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        assert client.post("/api/v1/auth/login", json={"email": outsider_email, "password": outsider_password}).status_code == 200
        uploaded = client.post("/api/v1/files", files={"upload": ("outsider.txt", BytesIO(b"private project test"), "text/plain")})
        assert uploaded.status_code == 201
        denied = client.post(f"/api/v1/projects/{project_id}/files/{uploaded.json()['id']}")
        assert denied.status_code == 403
