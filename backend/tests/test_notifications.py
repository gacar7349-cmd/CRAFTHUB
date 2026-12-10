from fastapi.testclient import TestClient

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.notifications.service import create_notification


def test_notification_is_private_and_can_be_read() -> None:
    password = "notification-test-password-123"
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = db.query(User).filter_by(email="notification-target@example.com").one_or_none()
            if not user:
                user = User(username="notification-target", email="notification-target@example.com", password_hash=hash_password(password), role="MEMBER", email_verified=True)
                db.add(user)
                db.commit()
                db.refresh(user)
            create_notification(db, user.id, "TEST", "Testbenachrichtigung", "Nur für diesen Nutzer sichtbar.", "Test", "notification")
            db.commit()
        assert client.post("/api/v1/auth/login", json={"email": "notification-target@example.com", "password": password}).status_code == 200
        notifications = client.get("/api/v1/notifications?unread=true").json()
        assert notifications
        notification_id = notifications[0]["id"]
        assert client.post(f"/api/v1/notifications/{notification_id}/read").status_code == 200
        assert client.post("/api/v1/notifications/read-all").status_code == 200
        assert client.get("/api/v1/notifications/unread-count").json()["count"] == 0
