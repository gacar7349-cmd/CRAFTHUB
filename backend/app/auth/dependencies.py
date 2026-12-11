from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.auth.models import ParentAccessGrant, ParentAccount, ParentSession, Role, User, UserSession
from backend.app.auth.role_policy import is_platform_admin
from backend.app.auth.security import fixed_session_expiry, hash_session_token, read_session
from backend.app.core.database import get_db

def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    value = request.cookies.get("crafthub_session")
    user_id = None
    if value and value.startswith("v2."):
        token = value[3:]
        session = db.scalar(select(UserSession).where(UserSession.token_hash == hash_session_token(token), UserSession.revoked_at.is_(None)))
        now = datetime.now(timezone.utc)
        expires_at = fixed_session_expiry(session.created_at, session.expires_at) if session else None
        if session and session.expires_at and expires_at < (session.expires_at.replace(tzinfo=timezone.utc) if session.expires_at.tzinfo is None else session.expires_at):
            session.expires_at = expires_at
        if session and expires_at and expires_at > now:
            user_id = session.user_id
            session.last_seen_at = now
        elif session:
            session.revoked_at = now
    else:
        user_id = read_session(value) if value else None
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentifizierung erforderlich.")
    if value and value.startswith("v2.") and session:
        db.commit()
    return user

def admin_user(user: User = Depends(current_user)) -> User:
    if not is_platform_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administratorrechte erforderlich.")
    return user


@dataclass
class ParentContext:
    grant: ParentAccessGrant
    session: ParentSession
    child: User


def parent_access(request: Request, db: Session = Depends(get_db)) -> ParentContext:
    value = request.cookies.get("crafthub_parent_session")
    if not value or not value.startswith("v1."):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Elternaufsicht muss authentifiziert werden.")
    session = db.scalar(select(ParentSession).where(ParentSession.token_hash == hash_session_token(value[3:]), ParentSession.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    session_expires = fixed_session_expiry(session.created_at, session.expires_at) if session else None
    if session and session.expires_at and session_expires < (session.expires_at.replace(tzinfo=timezone.utc) if session.expires_at.tzinfo is None else session.expires_at):
        session.expires_at = session_expires
    if not session or not session_expires or session_expires <= now:
        if session:
            session.revoked_at = now
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Elternsitzung ist abgelaufen.")
    grant = db.get(ParentAccessGrant, session.grant_id)
    grant_expires = grant.expires_at.replace(tzinfo=timezone.utc) if grant and grant.expires_at.tzinfo is None else (grant.expires_at if grant else None)
    account = db.get(ParentAccount, grant.parent_account_id) if grant and grant.parent_account_id else None
    child = db.get(User, grant.child_user_id) if grant else None
    if not grant or not account or not account.is_active or not account.password_hash or grant.revoked_at or not grant_expires or grant_expires <= now or not child or not child.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Elternzugriff ist nicht mehr gültig.")
    session.last_seen_at = now
    grant.last_used_at = now
    db.commit()
    return ParentContext(grant=grant, session=session, child=child)

def require_roles(*roles: Role):
    allowed = {role.value for role in roles}
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unzureichende Berechtigung.")
        return user
    return dependency
