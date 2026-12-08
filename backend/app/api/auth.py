from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user, admin_user
from backend.app.auth.models import RegistrationRequest, RegistrationStatus, User
from backend.app.auth.schemas import LoginRequest, RegisterRequest, RegistrationResponse, UserResponse
from backend.app.auth.security import expiry, hash_password, make_session, new_token, verify_password
from backend.app.core.config import get_settings
from backend.app.db import get_db

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

def expire_request(item: RegistrationRequest) -> None:
    expires_at = item.expires_at
    if expires_at.tzinfo is None: expires_at = expires_at.replace(tzinfo=timezone.utc)
    if item.status == RegistrationStatus.PENDING and expires_at <= datetime.now(timezone.utc): item.status = RegistrationStatus.EXPIRED

@router.post("/register", response_model=RegistrationResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    existing = db.scalar(select(User).where(or_(User.email == email, User.username == payload.username)))
    pending = db.scalar(select(RegistrationRequest).where(or_(RegistrationRequest.email == email, RegistrationRequest.username == payload.username)))
    if existing or (pending and pending.status in {RegistrationStatus.PENDING, RegistrationStatus.APPROVED}): raise HTTPException(409, "Benutzername oder E-Mail ist bereits registriert.")
    item = RegistrationRequest(username=payload.username, email=email, password_hash=hash_password(payload.password), verification_token=new_token(), expires_at=expiry())
    db.add(item); db.commit(); db.refresh(item)
    verification_url = None
    if get_settings().environment == "development":
        verification_url = "/api/v1/auth/verify-email?token=" + item.verification_token
    return RegistrationResponse(id=item.id, status=item.status.value, expires_at=item.expires_at, message="Registrierung gespeichert. Bitte E-Mail verifizieren und auf Admin-Freigabe warten.", verification_url=verification_url)

@router.get("/verify-email")
def verify_email(token: str, db: Session = Depends(get_db)):
    item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.verification_token == token))
    if not item: raise HTTPException(404, "Verifizierungslink ungültig.")
    expire_request(item)
    if item.status == RegistrationStatus.EXPIRED: db.commit(); raise HTTPException(410, "Diese Registrierungsanfrage ist abgelaufen.")
    item.email_verified = True; db.commit()
    return {"status": "verified", "message": "E-Mail-Adresse bestätigt. Die Anfrage wartet auf Admin-Freigabe."}

@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if not user or not verify_password(payload.password, user.password_hash): raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
    response.set_cookie("crafthub_session", make_session(user.id), httponly=True, secure=get_settings().environment == "production", samesite="lax", max_age=60*60*24*30)
    return {"status": "ok", "user": UserResponse.model_validate(user, from_attributes=True)}

@router.post("/logout")
def logout(response: Response):
    response.delete_cookie("crafthub_session"); return {"status": "ok"}

@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)): return user

@admin_router.get("/registrations")
def registrations(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(RegistrationRequest).order_by(RegistrationRequest.created_at.desc())).all(); changed = False
    for row in rows:
        before = row.status; expire_request(row); changed = changed or before != row.status
    if changed: db.commit()
    return [{"id": row.id, "username": row.username, "email": row.email, "status": row.status.value, "email_verified": row.email_verified, "created_at": row.created_at, "expires_at": row.expires_at} for row in rows]

@admin_router.post("/registrations/{request_id}/approve")
def approve(request_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(RegistrationRequest, request_id)
    if not item: raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    if item.status != RegistrationStatus.PENDING or not item.email_verified: db.commit(); raise HTTPException(409, "Anfrage ist nicht freigabefähig.")
    user = User(username=item.username, email=item.email, password_hash=item.password_hash, role="MEMBER", email_verified=True)
    item.status = RegistrationStatus.APPROVED; item.decided_at = datetime.now(timezone.utc); item.decided_by = admin.id
    db.add(user); db.commit(); return {"status": "approved", "user_id": user.id}

@admin_router.post("/registrations/{request_id}/reject")
def reject(request_id: int, reason: str = "", admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(RegistrationRequest, request_id)
    if not item: raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    if item.status != RegistrationStatus.PENDING: db.commit(); raise HTTPException(409, "Anfrage ist nicht mehr offen.")
    item.status = RegistrationStatus.REJECTED; item.rejection_reason = reason[:1000]; item.decided_at = datetime.now(timezone.utc); item.decided_by = admin.id
    db.commit(); return {"status": "rejected"}
