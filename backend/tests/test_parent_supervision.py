from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.app.auth.models import ParentSession, User
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS, hash_password
from backend.app.core.config import get_settings
from backend.app.db import SessionLocal
from backend.app.main import app


def test_under_16_registration_parent_gate_and_contact_review(monkeypatch: pytest.MonkeyPatch) -> None:
    suffix = uuid4().hex[:8]
    child_email = f"demo-child-{suffix}@example.com"
    parent_email = f"demo-parent-{suffix}@example.com"
    adult_email = f"demo-adult-{suffix}@example.com"
    child_password = "demo-child-password-123"
    adult_password = "demo-adult-password-123"
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "development")
    with TestClient(app) as child_client, TestClient(app) as owner_client, TestClient(app) as parent_client, TestClient(app) as adult_client:
        with SessionLocal() as db:
            adult = User(username=f"demo-adult-{suffix}", email=adult_email, password_hash=hash_password(adult_password), role="MEMBER", email_verified=True, birth_date=date(1990, 1, 1), age_group="ADULT_18_PLUS")
            db.add(adult)
            db.commit()
            db.refresh(adult)
            adult_id = adult.id
        missing_parent = child_client.post("/api/v1/auth/register", json={"username": f"missing-{suffix}", "email": f"missing-{suffix}@example.com", "password": child_password, "password_confirmation": child_password, "accept_terms": True, "accept_privacy": True, "accept_youth_safety": True, "birth_date": "2012-01-01"})
        assert missing_parent.status_code == 422

        registered = child_client.post("/api/v1/auth/register", json={"username": f"demo-child-{suffix}", "email": child_email, "password": child_password, "password_confirmation": child_password, "parent_email": parent_email, "accept_terms": True, "accept_privacy": True, "accept_youth_safety": True, "birth_date": "2012-01-01"})
        assert registered.status_code == 201
        registration = registered.json()
        assert registration["parental_consent_url"]
        assert registration["verification_url"]

        assert child_client.get(registration["verification_url"]).status_code == 200
        consent_token = parse_qs(urlparse(registration["parental_consent_url"]).query)["token"][0]
        assert child_client.get("/api/v1/auth/verify-parental-consent?token=" + consent_token).status_code == 200
        assert child_client.get("/api/v1/auth/verify-parental-consent?token=" + consent_token).status_code == 404

        assert owner_client.post("/api/v1/auth/login", json={"email": settings.owner_email, "password": settings.owner_password}).status_code == 200
        registrations = owner_client.get("/api/v1/admin/registrations").json()
        request_id = next(item["id"] for item in registrations if item["email"] == child_email)
        approved = owner_client.post(f"/api/v1/admin/registrations/{request_id}/approve")
        assert approved.status_code == 200
        parent_url = approved.json()["parent_access_url"]
        assert parent_url

        parent_token = parse_qs(urlparse(parent_url).fragment.split("?", 1)[1])["token"][0]
        assert parent_client.get("/api/v1/parent/access?token=" + parent_token).json()["status"] == "password_setup_required"
        setup = parent_client.post("/api/v1/parent/setup-password", json={"token": parent_token, "password": "demo-parent-password-123", "password_confirmation": "demo-parent-password-123"})
        assert setup.status_code == 200
        admin_users = owner_client.get("/api/v1/admin/users")
        assert admin_users.status_code == 200
        child_admin = next(item for item in admin_users.json() if item["id"] == approved.json()["user_id"])
        assert child_admin["parent_account"]["email"] == parent_email
        assert child_admin["parent_account"]["status"] == "ACTIVE"
        assert parent_client.get("/api/v1/parent/child").json()["age_group"] == "YOUTH_12_15"
        assert parent_client.post("/api/v1/parent/logout").status_code == 200
        assert parent_client.post("/api/v1/parent/login", json={"email": parent_email, "password": "demo-parent-password-123"}).status_code == 200
        with SessionLocal() as db:
            parent_session = db.query(ParentSession).order_by(ParentSession.created_at.desc()).first()
            assert parent_session is not None
            expires_at = parent_session.expires_at.replace(tzinfo=timezone.utc) if parent_session.expires_at.tzinfo is None else parent_session.expires_at
            remaining_seconds = (expires_at - datetime.now(timezone.utc)).total_seconds()
            assert 0 < remaining_seconds <= SESSION_MAX_AGE_SECONDS + 5

        assert child_client.post("/api/v1/auth/login", json={"email": child_email, "password": child_password}).status_code == 200
        assert adult_client.post("/api/v1/auth/login", json={"email": adult_email, "password": adult_password}).status_code == 200
        adult_request = adult_client.post(f"/api/v1/social/friends/requests/{approved.json()['user_id']}")
        assert adult_request.status_code == 201
        adult_request_id = adult_request.json()["id"]
        assert child_client.post(f"/api/v1/social/friends/requests/{adult_request_id}/accept").status_code == 409
        assert parent_client.post(f"/api/v1/parent/friend-requests/{adult_request_id}/approve").status_code == 200
        assert child_client.post(f"/api/v1/social/friends/requests/{adult_request_id}/accept").status_code == 200
        assert child_client.delete(f"/api/v1/social/friends/{adult_id}").status_code == 200
        friend_request = child_client.post(f"/api/v1/social/friends/requests/{adult_id}")
        assert friend_request.status_code == 201
        request_id = friend_request.json()["id"]
        assert adult_client.post(f"/api/v1/social/friends/requests/{request_id}/accept").status_code == 409
        assert parent_client.post(f"/api/v1/parent/friend-requests/{request_id}/approve").status_code == 200
        assert adult_client.post(f"/api/v1/social/friends/requests/{request_id}/accept").status_code == 200
