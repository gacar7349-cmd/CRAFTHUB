from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

def test_friend_request_accept_and_block() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            sender = db.query(User).filter_by(email="social-sender@example.com").one_or_none()
            receiver = db.query(User).filter_by(email="social-receiver@example.com").one_or_none()
            if not sender:
                sender = User(username="social-sender", email="social-sender@example.com", password_hash=hash_password("social-sender-password-123"), role="MEMBER", email_verified=True)
                receiver = User(username="social-receiver", email="social-receiver@example.com", password_hash=hash_password("social-receiver-password-123"), role="MEMBER", email_verified=True)
                db.add_all([sender, receiver]); db.commit(); db.refresh(sender); db.refresh(receiver)
            sender_id = sender.id
            receiver_id = receiver.id
        assert client.post("/api/v1/auth/login", json={"email": "social-sender@example.com", "password": "social-sender-password-123"}).status_code == 200
        request = client.post(f"/api/v1/social/friends/requests/{receiver_id}")
        assert request.status_code == 201
        request_id = request.json()["id"]
        assert client.post("/api/v1/auth/login", json={"email": "social-receiver@example.com", "password": "social-receiver-password-123"}).status_code == 200
        assert client.post(f"/api/v1/social/friends/requests/{request_id}/accept").status_code == 200
        assert client.post(f"/api/v1/social/blocks/{sender_id}").status_code == 200
