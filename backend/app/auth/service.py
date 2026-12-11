"""Application services for authenticated user sessions."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.app.auth.models import User, UserSession
from backend.app.auth.security import (
    SESSION_TTL,
    email_lookup,
    fixed_session_expiry,
    hash_password,
    hash_session_token,
    login_rate_limited,
    new_session_token,
    record_login_attempt,
    revoke_user_sessions,
    verify_password,
)
from backend.app.core.audit import add_audit_log


def session_hash_from_cookie(value: str | None) -> str | None:
    """Return the hash for a v2 user-session cookie, if it is validly shaped."""

    if not value or not value.startswith("v2."):
        return None
    return hash_session_token(value[3:])


def session_from_cookie(db: Session, value: str | None) -> UserSession | None:
    token_hash = session_hash_from_cookie(value)
    if not token_hash:
        return None
    return db.scalar(
        select(UserSession).where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
        )
    )


def create_user_session(
    db: Session,
    *,
    user_id: int,
    ip_address: str,
    user_agent: str | None,
) -> tuple[str, UserSession]:
    """Create a fresh five-hour session and remove stale session rows."""

    raw_token = new_session_token()
    now = datetime.now(timezone.utc)
    db.execute(
        delete(UserSession).where(
            (UserSession.expires_at <= now)
            | (
                UserSession.revoked_at.is_not(None)
                & (UserSession.revoked_at <= now - timedelta(days=30))
            )
        )
    )
    session = UserSession(
        user_id=user_id,
        token_hash=hash_session_token(raw_token),
        ip_address=ip_address,
        user_agent=user_agent,
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
    )
    db.add(session)
    return raw_token, session


def revoke_session_record(session: UserSession, *, now: datetime | None = None) -> None:
    session.revoked_at = now or datetime.now(timezone.utc)


def active_user_sessions(
    db: Session,
    *,
    user_id: int,
    current_hash: str | None,
    now: datetime | None = None,
) -> list[tuple[UserSession, datetime]]:
    """Return active sessions and normalize legacy expiry timestamps."""

    current_time = now or datetime.now(timezone.utc)
    rows = db.scalars(
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.last_seen_at.desc())
    ).all()
    active: list[tuple[UserSession, datetime]] = []
    for row in rows:
        effective_expiry = fixed_session_expiry(row.created_at, row.expires_at)
        if effective_expiry <= current_time:
            revoke_session_record(row, now=current_time)
            continue
        if row.expires_at.tzinfo is None or effective_expiry < row.expires_at:
            row.expires_at = effective_expiry
        active.append((row, effective_expiry))
    return active


def revoke_other_user_sessions(
    db: Session,
    *,
    user_id: int,
    current_hash: str | None,
    now: datetime | None = None,
) -> int:
    current_time = now or datetime.now(timezone.utc)
    rows = db.scalars(
        select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
    ).all()
    revoked = 0
    for session in rows:
        if session.token_hash != current_hash:
            revoke_session_record(session, now=current_time)
            revoked += 1
    return revoked


def login_user(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str,
    user_agent: str | None,
) -> tuple[User, str]:
    identifier = email_lookup(email)
    if login_rate_limited(db, email, ip_address):
        add_audit_log(db, actor_id=None, action="AUTH_LOGIN_BLOCKED", target_type="AUTH", details={"identifier": email, "ip_address": ip_address})
        db.commit()
        raise HTTPException(429, "Zu viele fehlgeschlagene Anmeldeversuche. Bitte später erneut versuchen.")
    user = db.scalar(select(User).where(func.lower(User.email) == identifier))
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        record_login_attempt(db, email, ip_address, False)
        add_audit_log(db, actor_id=user.id if user else None, action="AUTH_LOGIN_FAILED", target_type="USER" if user else "AUTH", target_id=str(user.id) if user else None, details={"identifier": email, "ip_address": ip_address, "inactive": bool(user and not user.is_active)})
        db.commit()
        raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
    record_login_attempt(db, email, ip_address, True)
    raw_session, _ = create_user_session(db, user_id=user.id, ip_address=ip_address, user_agent=user_agent)
    add_audit_log(db, actor_id=user.id, action="AUTH_LOGIN_SUCCESS", target_type="USER", target_id=str(user.id), details={"ip_address": ip_address, "user_agent": user_agent})
    db.commit()
    return user, raw_session


def logout_user(db: Session, *, cookie_value: str | None) -> None:
    session = session_from_cookie(db, cookie_value)
    if session:
        revoke_session_record(session)
        add_audit_log(db, actor_id=session.user_id, action="AUTH_LOGOUT", target_type="SESSION", target_id=str(session.id))
        db.commit()


def change_password(db: Session, *, user: User, current_password: str, new_password: str, current_hash: str | None) -> dict:
    if not verify_password(current_password, user.password_hash):
        add_audit_log(db, actor_id=user.id, action="AUTH_PASSWORD_CHANGE_FAILED", target_type="USER", target_id=str(user.id))
        db.commit()
        raise HTTPException(400, "Das aktuelle Passwort ist falsch.")
    user.password_hash = hash_password(new_password)
    revoked = revoke_user_sessions(db, user.id, except_token_hash=current_hash)
    add_audit_log(db, actor_id=user.id, action="AUTH_PASSWORD_CHANGED", target_type="USER", target_id=str(user.id), details={"revoked_sessions": revoked})
    db.commit()
    return {"status": "ok", "revoked_sessions": revoked}


def revoke_user_session(db: Session, *, user: User, session_id: int) -> None:
    session = db.get(UserSession, session_id)
    if not session or session.user_id != user.id or session.revoked_at is not None:
        raise HTTPException(404, "Session nicht gefunden.")
    revoke_session_record(session)
    add_audit_log(db, actor_id=user.id, action="AUTH_SESSION_REVOKED", target_type="SESSION", target_id=str(session.id))
    db.commit()
