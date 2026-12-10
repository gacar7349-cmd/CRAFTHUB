import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from argon2 import PasswordHasher
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from backend.app.auth.models import AuthAttempt
from backend.app.core.config import get_settings

_passwords = PasswordHasher()
_serializer = URLSafeTimedSerializer(get_settings().secret_key)
AUTH_FAILURE_WINDOW = timedelta(minutes=15)
MAX_IDENTIFIER_FAILURES = 5
MAX_IP_FAILURES = 25

def hash_password(password: str) -> str:
    return _passwords.hash(password)

def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _passwords.verify(password_hash, password)
    except Exception:
        return False


def login_rate_limited(db: Session, identifier: str, ip_address: str) -> bool:
    cutoff = datetime.now(timezone.utc) - AUTH_FAILURE_WINDOW
    db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < cutoff))
    identifier_failures = db.scalar(select(func.count(AuthAttempt.id)).where(AuthAttempt.identifier == identifier, AuthAttempt.succeeded.is_(False), AuthAttempt.created_at >= cutoff)) or 0
    ip_failures = db.scalar(select(func.count(AuthAttempt.id)).where(AuthAttempt.ip_address == ip_address, AuthAttempt.succeeded.is_(False), AuthAttempt.created_at >= cutoff)) or 0
    return identifier_failures >= MAX_IDENTIFIER_FAILURES or ip_failures >= MAX_IP_FAILURES


def record_login_attempt(db: Session, identifier: str, ip_address: str, succeeded: bool) -> None:
    db.add(AuthAttempt(identifier=identifier, ip_address=ip_address, succeeded=succeeded))

def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_session_token() -> str:
    return secrets.token_urlsafe(48)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def make_session(user_id: int) -> str:
    return _serializer.dumps({"user_id": user_id})

def read_session(value: str, max_age: int = 60 * 60 * 24 * 30) -> int | None:
    try:
        data = _serializer.loads(value, max_age=max_age)
        return int(data["user_id"])
    except (BadSignature, KeyError, TypeError, ValueError):
        return None

def expiry(hours: int = 24) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=hours)
