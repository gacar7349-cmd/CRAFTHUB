from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.auth.models import Role, User, UserSession
from backend.app.auth.security import hash_session_token, read_session
from backend.app.db import get_db

def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    value = request.cookies.get("crafthub_session")
    user_id = None
    if value and value.startswith("v2."):
        token = value[3:]
        session = db.scalar(select(UserSession).where(UserSession.token_hash == hash_session_token(token), UserSession.revoked_at.is_(None)))
        now = datetime.now(timezone.utc)
        expires_at = session.expires_at.replace(tzinfo=timezone.utc) if session and session.expires_at.tzinfo is None else (session.expires_at if session else None)
        if session and expires_at and expires_at > now:
            user_id = session.user_id
            session.last_seen_at = now
    else:
        user_id = read_session(value) if value else None
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentifizierung erforderlich.")
    return user

def admin_user(user: User = Depends(current_user)) -> User:
    if user.role not in {Role.OWNER.value, Role.ADMIN.value}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administratorrechte erforderlich.")
    return user

def require_roles(*roles: Role):
    allowed = {role.value for role in roles}
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unzureichende Berechtigung.")
        return user
    return dependency
