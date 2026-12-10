import json
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user, admin_user
from backend.app.auth.age import AgeGroup, age_group_for, requires_parental_consent
from backend.app.auth.models import AuditLog, ParentAccessGrant, ParentAccount, RegistrationRequest, RegistrationStatus, User, UserSession
from backend.app.auth.schemas import LoginRequest, PasswordChangeRequest, RegisterRequest, RegistrationResponse, UserResponse
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS, SESSION_TTL, email_lookup, expiry, fixed_session_expiry, hash_password, hash_session_token, login_rate_limited, new_session_token, new_token, record_login_attempt, verify_password
from backend.app.core.config import get_settings
from backend.app.db import get_db

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def audit_auth(db: Session, actor_id: int | None, action: str, target_type: str, target_id: str | None = None, details: dict | None = None) -> None:
    db.add(AuditLog(actor_id=actor_id, action=action, target_type=target_type, target_id=target_id, details=json.dumps(details or {}, ensure_ascii=False)))

def expire_request(item: RegistrationRequest) -> None:
    expires_at = item.expires_at
    if expires_at.tzinfo is None: expires_at = expires_at.replace(tzinfo=timezone.utc)
    if item.status == RegistrationStatus.PENDING and expires_at <= datetime.now(timezone.utc): item.status = RegistrationStatus.EXPIRED

@router.post("/register", response_model=RegistrationResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email)
    age_group = age_group_for(payload.birth_date).value
    parent_email = str(payload.parent_email) if payload.parent_email else None
    parent_token = new_token() if requires_parental_consent(age_group) else None
    now = datetime.now(timezone.utc)
    email_key = email_lookup(email)
    existing = db.scalar(select(User).where(or_(func.lower(User.email) == email_key, User.username == payload.username)))
    registration_rows = db.scalars(select(RegistrationRequest).where(or_(func.lower(RegistrationRequest.email) == email_key, RegistrationRequest.username == payload.username))).all()
    for registration in registration_rows:
        if registration.status == RegistrationStatus.APPROVED and not existing:
            db.delete(registration)
            continue
        if registration.status in {RegistrationStatus.PENDING, RegistrationStatus.APPROVED}:
            raise HTTPException(409, "Benutzername oder E-Mail ist bereits registriert.")
    item = RegistrationRequest(
        username=payload.username,
        email=email,
        password_hash=hash_password(payload.password),
        verification_token=new_token(),
        birth_date=payload.birth_date,
        age_group=age_group,
        parent_email=parent_email,
        parental_consent_token_hash=hash_session_token(parent_token) if parent_token else None,
        accepted_terms_at=now,
        accepted_privacy_at=now,
        accepted_youth_safety_at=now,
        expires_at=expiry(),
    )
    db.add(item); db.commit(); db.refresh(item)
    verification_url = None
    parental_consent_url = None
    if get_settings().environment == "development":
        verification_url = "/api/v1/auth/verify-email?token=" + item.verification_token
        if parent_token:
            parental_consent_url = "/api/v1/auth/verify-parental-consent?token=" + parent_token
    message = "Registrierung gespeichert. Bitte E-Mail verifizieren"
    if parent_token:
        message += " und die Elternfreigabe bestätigen"
    message += ". Danach muss ein Owner oder Admin den Zugang freigeben."
    return RegistrationResponse(id=item.id, status=item.status.value, expires_at=item.expires_at, message=message, verification_url=verification_url, parental_consent_url=parental_consent_url)

@router.get("/verify-email")
def verify_email(token: str, db: Session = Depends(get_db)):
    item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.verification_token == token))
    if not item: raise HTTPException(404, "Verifizierungslink ungültig.")
    expire_request(item)
    if item.status == RegistrationStatus.EXPIRED: db.commit(); raise HTTPException(410, "Diese Registrierungsanfrage ist abgelaufen.")
    item.email_verified = True
    item.verification_token = new_token()
    db.commit()
    return {"status": "verified", "message": "E-Mail-Adresse bestätigt. Die Anfrage wartet auf Admin-Freigabe."}


@router.get("/verify-parental-consent")
def verify_parental_consent(token: str, db: Session = Depends(get_db)):
    item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.parental_consent_token_hash == hash_session_token(token)))
    if not item:
        raise HTTPException(404, "Elternfreigabe-Link ungültig.")
    expire_request(item)
    if item.status == RegistrationStatus.EXPIRED:
        db.commit()
        raise HTTPException(410, "Diese Registrierungsanfrage ist abgelaufen.")
    if not requires_parental_consent(item.age_group or AgeGroup.ADULT_18_PLUS.value):
        raise HTTPException(409, "Für diese Registrierung ist keine Elternfreigabe erforderlich.")
    item.parental_consent_verified = True
    item.parental_consent_at = datetime.now(timezone.utc)
    item.parental_consent_token_hash = None
    audit_auth(db, None, "AUTH_PARENTAL_CONSENT_CONFIRMED", "REGISTRATION", str(item.id))
    db.commit()
    return {"status": "verified", "message": "Elternfreigabe bestätigt. Die Registrierung wartet weiterhin auf die Owner-/Admin-Freigabe."}

@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    provided_email = str(payload.email)
    identifier = email_lookup(provided_email)
    ip_address = request.client.host if request.client else "unknown"
    if login_rate_limited(db, provided_email, ip_address):
        audit_auth(db, None, "AUTH_LOGIN_BLOCKED", "AUTH", details={"identifier": provided_email, "ip_address": ip_address})
        db.commit()
        raise HTTPException(429, "Zu viele fehlgeschlagene Anmeldeversuche. Bitte später erneut versuchen.")
    user = db.scalar(select(User).where(func.lower(User.email) == identifier))
    if not user or not verify_password(payload.password, user.password_hash):
        record_login_attempt(db, provided_email, ip_address, False)
        audit_auth(db, user.id if user else None, "AUTH_LOGIN_FAILED", "USER" if user else "AUTH", str(user.id) if user else None, {"identifier": provided_email, "ip_address": ip_address})
        db.commit()
        raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
    record_login_attempt(db, provided_email, ip_address, True)
    raw_session = new_session_token()
    now = datetime.now(timezone.utc)
    db.execute(delete(UserSession).where((UserSession.expires_at <= now) | ((UserSession.revoked_at.is_not(None)) & (UserSession.revoked_at <= now - timedelta(days=30)))))
    db.add(UserSession(user_id=user.id, token_hash=hash_session_token(raw_session), ip_address=ip_address, user_agent=request.headers.get("user-agent"), created_at=now, last_seen_at=now, expires_at=now + SESSION_TTL))
    audit_auth(db, user.id, "AUTH_LOGIN_SUCCESS", "USER", str(user.id), {"ip_address": ip_address, "user_agent": request.headers.get("user-agent")})
    db.commit()
    response.set_cookie("crafthub_session", "v2." + raw_session, httponly=True, secure=get_settings().environment == "production", samesite="lax", max_age=SESSION_MAX_AGE_SECONDS, path="/")
    return {"status": "ok", "user": UserResponse.model_validate(user, from_attributes=True)}

@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    value = request.cookies.get("crafthub_session")
    if value and value.startswith("v2."):
        session = db.scalar(select(UserSession).where(UserSession.token_hash == hash_session_token(value[3:]), UserSession.revoked_at.is_(None)))
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            audit_auth(db, session.user_id, "AUTH_LOGOUT", "SESSION", str(session.id))
            db.commit()
    response.delete_cookie("crafthub_session", path="/"); return {"status": "ok"}

@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)): return user


@router.post("/password")
def change_password(payload: PasswordChangeRequest, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(payload.current_password, user.password_hash):
        audit_auth(db, user.id, "AUTH_PASSWORD_CHANGE_FAILED", "USER", str(user.id))
        db.commit()
        raise HTTPException(400, "Das aktuelle Passwort ist falsch.")

    user.password_hash = hash_password(payload.new_password)
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = hash_session_token(current_value[3:]) if current_value.startswith("v2.") else None
    now = datetime.now(timezone.utc)
    revoked = 0
    for session in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))).all():
        if session.token_hash != current_hash:
            session.revoked_at = now
            revoked += 1
    audit_auth(db, user.id, "AUTH_PASSWORD_CHANGED", "USER", str(user.id), {"revoked_sessions": revoked})
    db.commit()
    return {"status": "ok", "revoked_sessions": revoked}


@router.get("/sessions")
def sessions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = hash_session_token(current_value[3:]) if current_value.startswith("v2.") else None
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).order_by(UserSession.last_seen_at.desc())).all()
    active = []
    for row in rows:
        effective_expiry = fixed_session_expiry(row.created_at, row.expires_at)
        if effective_expiry <= now:
            row.revoked_at = now
            continue
        if row.expires_at.tzinfo is None or effective_expiry < row.expires_at:
            row.expires_at = effective_expiry
        active.append((row, effective_expiry))
    db.commit()
    return [{"id": row.id, "current": row.token_hash == current_hash, "ip_address": row.ip_address, "user_agent": row.user_agent, "created_at": row.created_at, "last_seen_at": row.last_seen_at, "expires_at": effective_expiry} for row, effective_expiry in active]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session = db.get(UserSession, session_id)
    if not session or session.user_id != user.id or session.revoked_at is not None:
        raise HTTPException(404, "Session nicht gefunden.")
    session.revoked_at = datetime.now(timezone.utc)
    audit_auth(db, user.id, "AUTH_SESSION_REVOKED", "SESSION", str(session.id))
    db.commit()


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    current_value = request.cookies.get("crafthub_session", "")
    current_hash = hash_session_token(current_value[3:]) if current_value.startswith("v2.") else None
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))).all()
    revoked = 0
    for session in rows:
        if session.token_hash != current_hash:
            session.revoked_at = now
            revoked += 1
    audit_auth(db, user.id, "AUTH_SESSIONS_REVOKED", "USER", str(user.id), {"count": revoked})
    db.commit()
    return {"status": "ok", "revoked": revoked}

@admin_router.get("/registrations")
def registrations(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(RegistrationRequest).order_by(RegistrationRequest.created_at.desc())).all(); changed = False
    for row in rows:
        before = row.status; expire_request(row); changed = changed or before != row.status
    if changed: db.commit()
    return [{"id": row.id, "username": row.username, "email": row.email, "status": row.status.value, "email_verified": row.email_verified, "birth_date": row.birth_date, "age_group": row.age_group or AgeGroup.ADULT_18_PLUS.value, "parent_email": row.parent_email, "parental_consent_required": requires_parental_consent(row.age_group or AgeGroup.ADULT_18_PLUS.value), "parental_consent_verified": row.parental_consent_verified, "created_at": row.created_at, "expires_at": row.expires_at} for row in rows]

@admin_router.post("/registrations/{request_id}/approve")
def approve(request_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(RegistrationRequest, request_id)
    if not item: raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    age_group = item.age_group or AgeGroup.ADULT_18_PLUS.value
    if item.status != RegistrationStatus.PENDING or not item.email_verified or not item.birth_date or (requires_parental_consent(age_group) and not item.parental_consent_verified):
        db.commit(); raise HTTPException(409, "Anfrage ist noch nicht freigabefähig. E-Mail, Altersdaten und gegebenenfalls Elternfreigabe müssen bestätigt sein.")
    user = User(username=item.username, email=item.email, password_hash=item.password_hash, role="MEMBER", email_verified=True, birth_date=item.birth_date, age_group=age_group, parental_consent_verified=item.parental_consent_verified)
    item.status = RegistrationStatus.APPROVED; item.decided_at = datetime.now(timezone.utc); item.decided_by = admin.id
    db.add(user); db.flush()
    parent_access_url = None
    if requires_parental_consent(age_group) and item.parent_email:
        parent_token = new_token()
        parent_email = item.parent_email
        parent_account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(parent_email)))
        db.add(ParentAccessGrant(child_user_id=user.id, parent_account_id=parent_account.id if parent_account else None, parent_email=parent_email, token_hash=hash_session_token(parent_token), expires_at=datetime.now(timezone.utc) + timedelta(days=30)))
        if get_settings().environment == "development":
            parent_access_url = "/#/parent?token=" + parent_token
    audit_auth(db, admin.id, "AUTH_PARENT_ACCESS_CREATED", "USER", str(user.id), {"parent_access_enabled": bool(parent_access_url or (requires_parental_consent(age_group) and item.parent_email))})
    db.commit(); return {"status": "approved", "user_id": user.id, "parent_access_url": parent_access_url}


@admin_router.post("/users/{user_id}/parent-access")
def issue_parent_access(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    child = db.get(User, user_id)
    if not child or not requires_parental_consent(child.age_group):
        raise HTTPException(404, "Kein betreutes Minderjährigenkonto gefunden.")
    previous = db.scalars(select(ParentAccessGrant).where(ParentAccessGrant.child_user_id == child.id, ParentAccessGrant.revoked_at.is_(None))).all()
    parent_email = previous[0].parent_email if previous else None
    if not parent_email:
        raise HTTPException(409, "Für dieses Konto ist keine Eltern-E-Mail hinterlegt.")
    now = datetime.now(timezone.utc)
    for grant in previous:
        grant.revoked_at = now
    token = new_token()
    account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(parent_email)))
    db.add(ParentAccessGrant(child_user_id=child.id, parent_account_id=account.id if account else None, parent_email=parent_email, token_hash=hash_session_token(token), expires_at=now + timedelta(days=30)))
    audit_auth(db, admin.id, "AUTH_PARENT_ACCESS_REISSUED", "USER", str(child.id), {"child_user_id": child.id})
    db.commit()
    return {"status": "issued", "parent_access_url": "/#/parent?token=" + token if get_settings().environment == "development" else None}

@admin_router.post("/registrations/{request_id}/reject")
def reject(request_id: int, reason: str = "", admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(RegistrationRequest, request_id)
    if not item: raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    if item.status != RegistrationStatus.PENDING: db.commit(); raise HTTPException(409, "Anfrage ist nicht mehr offen.")
    item.status = RegistrationStatus.REJECTED; item.rejection_reason = reason[:1000]; item.decided_at = datetime.now(timezone.utc); item.decided_by = admin.id
    db.commit(); return {"status": "rejected"}
