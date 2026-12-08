from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

def test_message_edit_reaction_and_delete() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            sender = db.query(User).filter_by(email="control-sender@example.com").one_or_none()
            recipient = db.query(User).filter_by(email="control-recipient@example.com").one_or_none()
            if not sender:
                sender = User(username="control-sender", email="control-sender@example.com", password_hash=hash_password("control-sender-password-123"), role="MEMBER", email_verified=True)
                recipient = User(username="control-recipient", email="control-recipient@example.com", password_hash=hash_password("control-recipient-password-123"), role="MEMBER", email_verified=True)
                db.add_all([sender, recipient]); db.commit(); db.refresh(sender); db.refresh(recipient)
            recipient_id = recipient.id
        assert client.post("/api/v1/auth/login", json={"email": "control-sender@example.com", "password": "control-sender-password-123"}).status_code == 200
        request = client.post(f"/api/v1/conversations/private/{recipient_id}").json()
        conversation_id = request["id"]
        with TestClient(app) as recipient_client:
            assert recipient_client.post("/api/v1/auth/login", json={"email": "control-recipient@example.com", "password": "control-recipient-password-123"}).status_code == 200
            assert recipient_client.post(f"/api/v1/conversations/requests/{request['request_id']}/accept").status_code == 200
        message = client.post(f"/api/v1/conversations/{conversation_id}/messages", json={"body": "Original"}).json()
        assert client.patch(f"/api/v1/conversations/{conversation_id}/messages/{message['id']}", json={"body": "Bearbeitet"}).status_code == 200
        assert client.post(f"/api/v1/conversations/{conversation_id}/messages/{message['id']}/reactions", json={"emoji": "👍"}).status_code == 200
        assert client.delete(f"/api/v1/conversations/{conversation_id}/messages/{message['id']}").status_code == 200
