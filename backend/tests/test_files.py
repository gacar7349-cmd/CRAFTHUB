from io import BytesIO
from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.social.models import Friendship

def test_private_file_upload_listing_and_download() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = db.query(User).filter_by(email="file-owner@example.com").one_or_none()
            if not user:
                user = User(username="file-owner", email="file-owner@example.com", password_hash=hash_password("file-owner-password-123"), role="MEMBER", email_verified=True); db.add(user); db.commit()
        assert client.post("/api/v1/auth/login", json={"email": "file-owner@example.com", "password": "file-owner-password-123"}).status_code == 200
        uploaded = client.post("/api/v1/files", files={"upload": ("notes.txt", BytesIO(b"private notes"), "text/plain")})
        assert uploaded.status_code == 201
        file_id = uploaded.json()["id"]
        assert client.get("/api/v1/files").json()[0]["name"] == "notes.txt"
        assert client.get(f"/api/v1/files/{file_id}/download").content == b"private notes"
        assert client.delete(f"/api/v1/files/{file_id}").status_code == 200


def test_chat_attachment_is_not_public_storage() -> None:
    credentials = [
        ("attachment-sender", "attachment-sender@example.com", "sender-password-123"),
        ("attachment-receiver", "attachment-receiver@example.com", "receiver-password-123"),
        ("attachment-outsider", "attachment-outsider@example.com", "outsider-password-123"),
    ]
    with SessionLocal() as db:
        users = []
        for username, email, password in credentials:
            user = db.query(User).filter_by(email=email).one_or_none()
            if not user:
                user = User(username=username, email=email, password_hash=hash_password(password), role="MEMBER", email_verified=True)
                db.add(user)
                db.flush()
            users.append(user)
        if not db.query(Friendship).filter_by(user_id=users[0].id, friend_id=users[1].id).one_or_none():
            db.add_all([Friendship(user_id=users[0].id, friend_id=users[1].id), Friendship(user_id=users[1].id, friend_id=users[0].id)])
        db.commit()

    with TestClient(app) as sender_client, TestClient(app) as receiver_client, TestClient(app) as outsider_client:
        for client, (_, email, password) in zip((sender_client, receiver_client, outsider_client), credentials):
            assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200
        conversation = sender_client.post(f"/api/v1/conversations/private/{users[1].id}").json()
        attached = sender_client.post(f"/api/v1/conversations/{conversation['id']}/attachments", files={"upload": ("private.txt", BytesIO(b"private chat file"), "text/plain")})
        assert attached.status_code == 200
        file_id = attached.json()["attachment"]["id"]
        assert sender_client.get("/api/v1/files").json() == []
        assert receiver_client.get("/api/v1/files").json() == []
        assert receiver_client.get(f"/api/v1/files/{file_id}/download").content == b"private chat file"
        assert outsider_client.get(f"/api/v1/files/{file_id}/download").status_code == 403
        assert sender_client.delete(f"/api/v1/conversations/{conversation['id']}/messages/{attached.json()['id']}").status_code == 200


def test_binary_upload_must_match_declared_extension() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = db.query(User).filter_by(email="file-signature@example.com").one_or_none()
            if not user:
                user = User(username="file-signature", email="file-signature@example.com", password_hash=hash_password("file-signature-password-123"), role="MEMBER", email_verified=True)
                db.add(user)
                db.commit()
        assert client.post("/api/v1/auth/login", json={"email": "file-signature@example.com", "password": "file-signature-password-123"}).status_code == 200
        rejected = client.post("/api/v1/files", files={"upload": ("image.png", BytesIO(b"not an image"), "image/png")})
        assert rejected.status_code == 415
