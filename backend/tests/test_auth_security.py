from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth.models import User
from backend.app.auth.security import hash_password
from backend.app.db import SessionLocal
from backend.app.main import app


def test_login_bruteforce_is_rate_limited() -> None:
    email = f"rate-limit-{uuid4().hex}@example.com"
    with SessionLocal() as db:
        db.add(User(username="rate-limit-" + uuid4().hex[:8], email=email, password_hash=hash_password("correct-password-123"), role="MEMBER", email_verified=True))
        db.commit()

    with TestClient(app) as client:
        for _ in range(5):
            assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password-123"}).status_code == 401
        limited = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password-123"})
        assert limited.status_code == 429
