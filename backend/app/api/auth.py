from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user, admin_user
from backend.app.auth.models import User
from backend.app.auth.schemas import LoginRequest, PasswordChangeRequest, RegisterRequest, RegistrationResponse, UserResponse
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS
from backend.app.auth.service import (
    active_user_sessions,
    change_password as change_password_service,
    login_user,
    revoke_other_user_sessions,
    revoke_user_session as revoke_user_session_service,
    session_hash_from_cookie,
    logout_user,
)
from backend.app.auth.registration_service import (
    approve_registration as approve_registration_service,
    issue_parent_access as issue_parent_access_service,
    list_registrations as list_registrations_service,
    register as register_service,
    reject_registration as reject_registration_service,
    verify_email as verify_email_service,
    verify_parental_consent as verify_parental_consent_service,
)
from backend.app.core.config import get_settings
from backend.app.core.audit import add_audit_log
from backend.app.core.database import get_db

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def audit_auth(db: Session, actor_id: int | None, action: str, target_type: str, target_id: str | None = None, details: dict | None = None) -> None:
    add_audit_log(db, actor_id=actor_id, action=action, target_type=target_type, target_id=target_id, details=details)

@router.post("/register", response_model=RegistrationResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    return register_service(db, payload=payload)

@router.get("/verify-email")
def verify_email(token: str, db: Session = Depends(get_db)):
    return verify_email_service(db, token=token)


@router.get("/verify-parental-consent")
def verify_parental_consent(token: str, db: Session = Depends(get_db)):
    return verify_parental_consent_service(db, token=token)

@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    ip_address = request.client.host if request.client else "unknown"
    user, raw_session = login_user(db, email=str(payload.email), password=payload.password, ip_address=ip_address, user_agent=request.headers.get("user-agent"))
    response.set_cookie("crafthub_session", "v2." + raw_session, httponly=True, secure=get_settings().environment == "production", samesite="lax", max_age=SESSION_MAX_AGE_SECONDS, path="/")
    return {"status": "ok", "user": UserResponse.model_validate(user, from_attributes=True)}

@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    logout_user(db, cookie_value=request.cookies.get("crafthub_session"))
    response.delete_cookie("crafthub_session", path="/"); return {"status": "ok"}

@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)): return user


@router.post("/password")
def change_password(payload: PasswordChangeRequest, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = session_hash_from_cookie(current_value)
    return change_password_service(db, user=user, current_password=payload.current_password, new_password=payload.new_password, current_hash=current_hash)


@router.get("/sessions")
def sessions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = session_hash_from_cookie(current_value)
    now = datetime.now(timezone.utc)
    active = active_user_sessions(db, user_id=user.id, current_hash=current_hash, now=now)
    db.commit()
    return [{"id": row.id, "current": row.token_hash == current_hash, "ip_address": row.ip_address, "user_agent": row.user_agent, "created_at": row.created_at, "last_seen_at": row.last_seen_at, "expires_at": effective_expiry} for row, effective_expiry in active]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    revoke_user_session_service(db, user=user, session_id=session_id)


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = session_hash_from_cookie(current_value)
    revoked = revoke_other_user_sessions(db, user_id=user.id, current_hash=current_hash)
    audit_auth(db, user.id, "AUTH_SESSIONS_REVOKED", "USER", str(user.id), {"count": revoked})
    db.commit()
    return {"status": "ok", "revoked": revoked}

@admin_router.get("/registrations")
def registrations(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return list_registrations_service(db)

@admin_router.post("/registrations/{request_id}/approve")
def approve(request_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return approve_registration_service(db, request_id=request_id, admin_id=admin.id)


@admin_router.post("/users/{user_id}/parent-access")
def issue_parent_access(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return issue_parent_access_service(db, user_id=user_id, admin_id=admin.id)

@admin_router.post("/registrations/{request_id}/reject")
def reject(request_id: int, reason: str = "", admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return reject_registration_service(db, request_id=request_id, reason=reason, admin_id=admin.id)
