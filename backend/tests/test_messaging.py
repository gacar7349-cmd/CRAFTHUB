from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

def test_private_message_requires_membership_and_persists() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            sender = db.query(User).filter_by(email="chat-sender@example.com").one_or_none()
            recipient = db.query(User).filter_by(email="chat-recipient@example.com").one_or_none()
            outsider = db.query(User).filter_by(email="chat-outsider@example.com").one_or_none()
            if not sender:
                sender = User(username="chat-sender", email="chat-sender@example.com", password_hash=hash_password("sender-password-123"), role="MEMBER", email_verified=True)
                recipient = User(username="chat-recipient", email="chat-recipient@example.com", password_hash=hash_password("recipient-password-123"), role="MEMBER", email_verified=True)
                outsider = User(username="chat-outsider", email="chat-outsider@example.com", password_hash=hash_password("outsider-password-123"), role="MEMBER", email_verified=True)
                db.add_all([sender, recipient, outsider]); db.commit(); db.refresh(sender); db.refresh(recipient); db.refresh(outsider)
            recipient_id = recipient.id; outsider_id = outsider.id
        assert client.post("/api/v1/auth/login", json={"email": "chat-sender@example.com", "password": "sender-password-123"}).status_code == 200
        request = client.post(f"/api/v1/conversations/private/{recipient_id}").json()
        conversation_id = request["id"]
        with TestClient(app) as recipient_client:
            assert recipient_client.post("/api/v1/auth/login", json={"email": "chat-recipient@example.com", "password": "recipient-password-123"}).status_code == 200
            assert recipient_client.post(f"/api/v1/conversations/requests/{request['request_id']}/accept").status_code == 200
        assert client.post(f"/api/v1/conversations/{conversation_id}/messages", json={"body": "Hallo Team"}).status_code == 200
        assert client.get(f"/api/v1/conversations/{conversation_id}/messages").json()[-1]["body"] == "Hallo Team"
        assert client.post("/api/v1/auth/login", json={"email": "chat-outsider@example.com", "password": "outsider-password-123"}).status_code == 200
        assert client.get(f"/api/v1/conversations/{conversation_id}/messages").status_code == 403
