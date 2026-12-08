import secrets
from datetime import datetime, timedelta, timezone
from argon2 import PasswordHasher
from itsdangerous import BadSignature, URLSafeTimedSerializer
from backend.app.core.config import get_settings

_passwords = PasswordHasher()
_serializer = URLSafeTimedSerializer(get_settings().secret_key)

def hash_password(password: str) -> str:
    return _passwords.hash(password)

def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _passwords.verify(password_hash, password)
    except Exception:
        return False

def new_token() -> str:
    return secrets.token_urlsafe(32)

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
