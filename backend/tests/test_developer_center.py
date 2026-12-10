from fastapi.testclient import TestClient
from uuid import uuid4

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app


def _ensure_user(username: str, email: str, role: str, password: str) -> User:
    with SessionLocal() as db:
        user = db.query(User).filter_by(email=email).one_or_none()
        if not user:
            user = User(username=username, email=email, password_hash=hash_password(password), role=role, email_verified=True)
            db.add(user)
            db.commit()
            db.refresh(user)
        return user


def test_developer_center_profile_skills_requests_and_tasks() -> None:
    owner_password = "developer-center-owner-password-123"
    reviewer_password = "developer-center-reviewer-password-123"
    member_password = "developer-center-member-password-123"
    viewer_password = "developer-center-viewer-password-123"
    owner = _ensure_user("dc-owner", "dc-owner@example.com", "OWNER", owner_password)
    reviewer = _ensure_user("dc-reviewer", "dc-reviewer@example.com", "ADMIN", reviewer_password)
    member = _ensure_user("dc-member", "dc-member@example.com", "DEVELOPER", member_password)
    viewer = _ensure_user("dc-viewer", "dc-viewer@example.com", "MEMBER", viewer_password)

    with TestClient(app) as owner_client, TestClient(app) as reviewer_client, TestClient(app) as member_client, TestClient(app) as viewer_client:
        assert owner_client.post("/api/v1/auth/login", json={"email": owner.email, "password": owner_password}).status_code == 200
        assert reviewer_client.post("/api/v1/auth/login", json={"email": reviewer.email, "password": reviewer_password}).status_code == 200
        assert member_client.post("/api/v1/auth/login", json={"email": member.email, "password": member_password}).status_code == 200
        assert viewer_client.post("/api/v1/auth/login", json={"email": viewer.email, "password": viewer_password}).status_code == 200

        profile = member_client.patch("/api/v1/developer-center/profile", json={"display_name": "CraftHub Developer", "availability": "AVAILABLE"})
        assert profile.status_code == 200
        skills = member_client.get("/api/v1/developer-center/skills").json()
        assert skills
        request = member_client.post("/api/v1/developer-center/skill-requests", json={"skill_id": skills[0]["id"], "requested_level": 3, "message": "Praxisnachweis liegt vor."})
        assert request.status_code == 201
        request_id = request.json()["id"]
        assert reviewer_client.post(f"/api/v1/developer-center/skill-requests/{request_id}/approve").status_code == 200

        grant = owner_client.post("/api/v1/developer-center/permissions/grants", json={"user_id": member.id, "permission_code": "CAN_ASSIGN_DEVELOPER_TASKS"})
        assert grant.status_code in {201, 409}
        project = owner_client.post("/api/v1/projects", json={"name": "Center Test " + uuid4().hex[:8], "description": "Developer-Center-Test", "visibility": "PRIVATE"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        assert owner_client.post(f"/api/v1/projects/{project_id}/members", json={"user_id": member.id, "role": "DEVELOPER"}).status_code == 200
        project_task = member_client.post("/api/v1/developer-center/tasks", json={"title": "Projektaufgabe", "project_id": project_id})
        assert project_task.status_code == 201
        assert project_task.json()["project"]["id"] == project_id
        suggestions = owner_client.get(f"/api/v1/developer-center/task-assignment-suggestions?project_id={project_id}")
        assert suggestions.status_code == 200
        assert any(item["user_id"] == member.id for item in suggestions.json())
        assert viewer_client.get("/api/v1/developer-center/task-assignment-suggestions").status_code == 403
        task = member_client.post("/api/v1/developer-center/tasks", json={"title": "Center-Integration testen", "description": "API-Rechte und Audit prüfen.", "assignee_id": reviewer.id})
        assert task.status_code == 201
        task_id = task.json()["id"]
        assert member_client.get(f"/api/v1/developer-center/tasks/{task_id}").json()["history"]
        comment = member_client.post(f"/api/v1/developer-center/tasks/{task_id}/comments", json={"body": "Bitte im Review prüfen."})
        assert comment.status_code == 201
        assert member_client.get(f"/api/v1/developer-center/tasks/{task_id}").json()["comments"][0]["body"] == "Bitte im Review prüfen."
        assert member_client.patch(f"/api/v1/developer-center/tasks/{task_id}", json={"priority": 4}).status_code == 200
        assert member_client.patch(f"/api/v1/developer-center/tasks/{task_id}/status", json={"status": "IN_PROGRESS"}).status_code == 200
        review = member_client.post(f"/api/v1/developer-center/tasks/{task_id}/submit-review")
        assert review.status_code == 200
        approval_id = review.json()["id"]
        assert member_client.post(f"/api/v1/developer-center/tasks/{task_id}/approvals/{approval_id}/approve", json={"comment": "Eigene Freigabe darf nicht funktionieren."}).status_code == 403
        approved = reviewer_client.post(f"/api/v1/developer-center/tasks/{task_id}/approvals/{approval_id}/approve", json={"comment": "Geprüft."})
        assert approved.status_code == 200 and approved.json()["task_status"] == "DONE"
        removable = member_client.post("/api/v1/developer-center/tasks", json={"title": "Temporäre Testaufgabe"})
        assert removable.status_code == 201
        assert member_client.delete(f"/api/v1/developer-center/tasks/{removable.json()['id']}").status_code == 204
        assert reviewer_client.get("/api/v1/developer-center/audit").status_code == 200
