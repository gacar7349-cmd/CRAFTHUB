import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from argon2 import PasswordHasher
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from backend.app.auth.models import AuthAttempt, UserSession
from backend.app.core.config import get_settings

_passwords = PasswordHasher()
_serializer = URLSafeTimedSerializer(get_settings().secret_key)
AUTH_FAILURE_WINDOW = timedelta(minutes=15)
MAX_IDENTIFIER_FAILURES = 5
MAX_IP_FAILURES = 25
SESSION_TTL = timedelta(hours=5)
SESSION_MAX_AGE_SECONDS = int(SESSION_TTL.total_seconds())
LEGACY_SESSION_MAX_AGE_SECONDS = SESSION_MAX_AGE_SECONDS

def hash_password(password: str) -> str:
    return _passwords.hash(password)

def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _passwords.verify(password_hash, password)
    except Exception:
        return False


def login_rate_limited(db: Session, identifier: str, ip_address: str) -> bool:
    cutoff = datetime.now(timezone.utc) - AUTH_FAILURE_WINDOW
    identifier_key = email_lookup(identifier)
    db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < cutoff))
    identifier_failures = db.scalar(select(func.count(AuthAttempt.id)).where(func.lower(AuthAttempt.identifier) == identifier_key, AuthAttempt.succeeded.is_(False), AuthAttempt.created_at >= cutoff)) or 0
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


def revoke_user_sessions(db: Session, user_id: int, *, except_token_hash: str | None = None) -> int:
    """Revoke every active session for a user, optionally keeping one session alive."""
    now = datetime.now(timezone.utc)
    sessions = db.scalars(
        select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
    ).all()
    revoked = 0
    for session in sessions:
        if except_token_hash and session.token_hash == except_token_hash:
            continue
        session.revoked_at = now
        revoked += 1
    return revoked


def email_lookup(value: str) -> str:
    """Return a comparison key without changing the stored/displayed address."""
    return value.strip().casefold()


def fixed_session_expiry(created_at: datetime, stored_expires_at: datetime | None) -> datetime:
    """Apply the hard lifetime even to sessions created before the policy change."""
    created = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at
    stored = stored_expires_at.replace(tzinfo=timezone.utc) if stored_expires_at and stored_expires_at.tzinfo is None else stored_expires_at
    hard_expiry = created + SESSION_TTL
    return min(stored, hard_expiry) if stored else hard_expiry

def make_session(user_id: int) -> str:
    return _serializer.dumps({"user_id": user_id})

def read_session(value: str, max_age: int = LEGACY_SESSION_MAX_AGE_SECONDS) -> int | None:
    try:
        data = _serializer.loads(value, max_age=max_age)
        return int(data["user_id"])
    except (BadSignature, KeyError, TypeError, ValueError):
        return None

def expiry(hours: int = 24) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=hours)
