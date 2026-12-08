from io import BytesIO
from fastapi.testclient import TestClient
from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app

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
