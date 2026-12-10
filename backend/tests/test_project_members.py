from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app


def _ensure_project_user(username: str, email: str, password: str) -> User:
    with SessionLocal() as db:
        user = db.query(User).filter_by(email=email).one_or_none()
        if not user:
            user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
            db.add(user)
            db.commit()
            db.refresh(user)
        return user


def test_project_member_roles_are_protected() -> None:
    owner_password = "project-members-owner-123"
    developer_password = "project-members-developer-123"
    guest_password = "project-members-guest-123"
    owner = _ensure_project_user("project-members-owner", "project-members-owner@example.com", owner_password)
    developer = _ensure_project_user("project-members-developer", "project-members-developer@example.com", developer_password)
    guest = _ensure_project_user("project-members-guest", "project-members-guest@example.com", guest_password)

    with TestClient(app) as owner_client, TestClient(app) as developer_client, TestClient(app) as guest_client:
        assert owner_client.post("/api/v1/auth/login", json={"email": owner.email, "password": owner_password}).status_code == 200
        project = owner_client.post("/api/v1/projects", json={"name": "Member Test " + uuid4().hex[:8], "visibility": "PRIVATE"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        members = owner_client.get(f"/api/v1/projects/{project_id}/members")
        assert members.status_code == 200
        assert any(item["user_id"] == owner.id and item["project_role"] == "OWNER" for item in members.json())
        assert owner_client.post(f"/api/v1/projects/{project_id}/members", json={"user_id": developer.id, "role": "DEVELOPER"}).status_code == 200
        assert owner_client.patch(f"/api/v1/projects/{project_id}/members/{developer.id}", json={"role": "ADMIN"}).status_code == 200
        assert owner_client.delete(f"/api/v1/projects/{project_id}/members/{owner.id}").status_code == 403
        assert developer_client.post("/api/v1/auth/login", json={"email": developer.email, "password": developer_password}).status_code == 200
        assert guest_client.post("/api/v1/auth/login", json={"email": guest.email, "password": guest_password}).status_code == 200
        assert guest_client.post(f"/api/v1/projects/{project_id}/members", json={"user_id": owner.id, "role": "VIEWER"}).status_code == 403
        invitation = owner_client.post(f"/api/v1/projects/{project_id}/invitations", json={"user_id": guest.id, "role": "DEVELOPER"})
        assert invitation.status_code == 201
        incoming = guest_client.get("/api/v1/projects/invitations")
        assert incoming.status_code == 200 and incoming.json()[0]["status"] == "PENDING"
        assert guest_client.post(f"/api/v1/projects/invitations/{invitation.json()['id']}/accept").status_code == 200
        assert owner_client.delete(f"/api/v1/projects/{project_id}/members/{developer.id}").status_code == 204
        second_invitation = owner_client.post(f"/api/v1/projects/{project_id}/invitations", json={"user_id": developer.id, "role": "VIEWER"})
        assert second_invitation.status_code == 201
        assert developer_client.post(f"/api/v1/projects/invitations/{second_invitation.json()['id']}/reject").status_code == 200
