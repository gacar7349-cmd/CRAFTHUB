from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

def test_bug_report_status_and_comments() -> None:
    with TestClient(app) as client, TestClient(app) as outsider_client:
        with SessionLocal() as db:
            user = db.query(User).filter_by(email="bug-reporter@example.com").one_or_none()
            if not user:
                user = User(username="bug-reporter", email="bug-reporter@example.com", password_hash=hash_password("bug-reporter-password-123"), role="DEVELOPER", email_verified=True); db.add(user); db.commit()
            outsider = db.query(User).filter_by(email="bug-outsider@example.com").one_or_none()
            if not outsider:
                outsider = User(username="bug-outsider", email="bug-outsider@example.com", password_hash=hash_password("bug-outsider-password-123"), role="MEMBER", email_verified=True); db.add(outsider); db.commit()
        assert client.post("/api/v1/auth/login", json={"email": "bug-reporter@example.com", "password": "bug-reporter-password-123"}).status_code == 200
        created = client.post("/api/v1/developer/bugs", json={"title": "Plugin startet nicht", "description": "Server crasht beim Start", "stacktrace": "java.lang.Exception: test"})
        assert created.status_code == 201
        bug_id = created.json()["id"]
        assert outsider_client.post("/api/v1/auth/login", json={"email": "bug-outsider@example.com", "password": "bug-outsider-password-123"}).status_code == 200
        assert outsider_client.get(f"/api/v1/developer/bugs/{bug_id}").status_code == 403
        assert outsider_client.post(f"/api/v1/developer/bugs/{bug_id}/comments", json={"body": "Darf ich nicht sehen."}).status_code == 403
        assert client.patch(f"/api/v1/developer/bugs/{bug_id}/status", json={"status": "IN_PROGRESS"}).status_code == 200
        assert client.post(f"/api/v1/developer/bugs/{bug_id}/comments", json={"body": "Ich prüfe den Stacktrace."}).status_code == 200
        detail = client.get(f"/api/v1/developer/bugs/{bug_id}").json()
        assert detail["status"] == "IN_PROGRESS"
        assert detail["comments"][0]["body"] == "Ich prüfe den Stacktrace."
