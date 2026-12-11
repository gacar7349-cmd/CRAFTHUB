from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import AgeGroup, age_group_for, requires_parental_consent
from backend.app.auth.models import ParentAccessGrant, ParentAccount, RegistrationRequest, RegistrationStatus, User
from backend.app.auth.schemas import RegisterRequest, RegistrationResponse
from backend.app.auth.security import email_lookup, expiry, hash_password, hash_session_token, new_token
from backend.app.core.audit import add_audit_log
from backend.app.core.config import get_settings


def audit_auth(db: Session, actor_id: int | None, action: str, target_type: str, target_id: str | None = None, details: dict | None = None) -> None:
    add_audit_log(db, actor_id=actor_id, action=action, target_type=target_type, target_id=target_id, details=details)


def expire_request(item: RegistrationRequest) -> None:
    expires_at = item.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if item.status == RegistrationStatus.PENDING and expires_at <= datetime.now(timezone.utc):
        item.status = RegistrationStatus.EXPIRED


def register(db: Session, *, payload: RegisterRequest) -> RegistrationResponse:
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
    db.add(item)
    db.commit()
    db.refresh(item)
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
    return RegistrationResponse(
        id=item.id,
        status=item.status.value,
        expires_at=item.expires_at,
        message=message,
        verification_url=verification_url,
        parental_consent_url=parental_consent_url,
    )


def verify_email(db: Session, *, token: str) -> dict:
    item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.verification_token == token))
    if not item:
        raise HTTPException(404, "Verifizierungslink ungültig.")
    expire_request(item)
    if item.status == RegistrationStatus.EXPIRED:
        db.commit()
        raise HTTPException(410, "Diese Registrierungsanfrage ist abgelaufen.")
    item.email_verified = True
    item.verification_token = new_token()
    db.commit()
    return {"status": "verified", "message": "E-Mail-Adresse bestätigt. Die Anfrage wartet auf Admin-Freigabe."}


def verify_parental_consent(db: Session, *, token: str) -> dict:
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


def list_registrations(db: Session) -> list[dict]:
    rows = db.scalars(select(RegistrationRequest).order_by(RegistrationRequest.created_at.desc())).all()
    changed = False
    for row in rows:
        before = row.status
        expire_request(row)
        changed = changed or before != row.status
    if changed:
        db.commit()
    return [
        {
            "id": row.id,
            "username": row.username,
            "email": row.email,
            "status": row.status.value,
            "email_verified": row.email_verified,
            "birth_date": row.birth_date,
            "age_group": row.age_group or AgeGroup.ADULT_18_PLUS.value,
            "parent_email": row.parent_email,
            "parental_consent_required": requires_parental_consent(row.age_group or AgeGroup.ADULT_18_PLUS.value),
            "parental_consent_verified": row.parental_consent_verified,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
        }
        for row in rows
    ]


def approve_registration(db: Session, *, request_id: int, admin_id: int) -> dict:
    item = db.get(RegistrationRequest, request_id)
    if not item:
        raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    age_group = item.age_group or AgeGroup.ADULT_18_PLUS.value
    if item.status != RegistrationStatus.PENDING or not item.email_verified or not item.birth_date or (requires_parental_consent(age_group) and not item.parental_consent_verified):
        db.commit()
        raise HTTPException(409, "Anfrage ist noch nicht freigabefähig. E-Mail, Altersdaten und gegebenenfalls Elternfreigabe müssen bestätigt sein.")
    user = User(username=item.username, email=item.email, password_hash=item.password_hash, role="MEMBER", email_verified=True, birth_date=item.birth_date, age_group=age_group, parental_consent_verified=item.parental_consent_verified)
    item.status = RegistrationStatus.APPROVED
    item.decided_at = datetime.now(timezone.utc)
    item.decided_by = admin_id
    db.add(user)
    db.flush()
    parent_access_url = None
    if requires_parental_consent(age_group) and item.parent_email:
        parent_token = new_token()
        parent_email = item.parent_email
        parent_account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(parent_email)))
        db.add(ParentAccessGrant(child_user_id=user.id, parent_account_id=parent_account.id if parent_account else None, parent_email=parent_email, token_hash=hash_session_token(parent_token), expires_at=datetime.now(timezone.utc) + timedelta(days=30)))
        if get_settings().environment == "development":
            parent_access_url = "/#/parent?token=" + parent_token
    audit_auth(db, admin_id, "AUTH_PARENT_ACCESS_CREATED", "USER", str(user.id), {"parent_access_enabled": bool(parent_access_url or (requires_parental_consent(age_group) and item.parent_email))})
    db.commit()
    return {"status": "approved", "user_id": user.id, "parent_access_url": parent_access_url}


def issue_parent_access(db: Session, *, user_id: int, admin_id: int) -> dict:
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
    audit_auth(db, admin_id, "AUTH_PARENT_ACCESS_REISSUED", "USER", str(child.id), {"child_user_id": child.id})
    db.commit()
    return {"status": "issued", "parent_access_url": "/#/parent?token=" + token if get_settings().environment == "development" else None}


def reject_registration(db: Session, *, request_id: int, reason: str, admin_id: int) -> dict:
    item = db.get(RegistrationRequest, request_id)
    if not item:
        raise HTTPException(404, "Anfrage nicht gefunden.")
    expire_request(item)
    if item.status != RegistrationStatus.PENDING:
        db.commit()
        raise HTTPException(409, "Anfrage ist nicht mehr offen.")
    item.status = RegistrationStatus.REJECTED
    item.rejection_reason = reason[:1000]
    item.decided_at = datetime.now(timezone.utc)
    item.decided_by = admin_id
    db.commit()
    return {"status": "rejected"}
