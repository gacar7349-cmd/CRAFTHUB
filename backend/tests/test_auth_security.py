from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth.models import User, UserSession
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


def test_inactive_accounts_cannot_create_sessions() -> None:
    email = f"inactive-{uuid4().hex}@example.com"
    password = "inactive-password-123"
    with SessionLocal() as db:
        user = User(username="inactive-" + uuid4().hex[:10], email=email, password_hash=hash_password(password), role="MEMBER", is_active=False, email_verified=True)
        db.add(user)
        db.commit()
        user_id = user.id

    with TestClient(app) as client:
        response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert response.status_code == 401
        assert not client.cookies.get("crafthub_session")

    with SessionLocal() as db:
        assert db.query(UserSession).filter(UserSession.user_id == user_id).count() == 0
