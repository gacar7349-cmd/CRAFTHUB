"""Application services for Developer Center profiles, skills and permissions."""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.models import Role, User
from backend.app.auth.permissions import ensure_permission
from backend.app.core.audit import add_audit_log, list_audit_events
from backend.app.developer.center_models import (
    DeveloperProfile,
    DeveloperSkill,
    PermissionDefinition,
    Skill,
    SkillRequest,
    SkillRequestStatus,
    UserPermissionGrant,
    utcnow,
)
from backend.app.notifications.service import create_notification, notify_roles


def audit(db: Session, actor: User, action: str, target_type: str, target_id: int | str | None, details: dict | None = None) -> None:
    add_audit_log(db, actor_id=actor.id, action=action, target_type=target_type, target_id=target_id, details=details)


def developer_audit(
    db: Session,
    *,
    user: User,
    category: str | None,
    target_type: str | None,
    actor_id: int | None,
    before_id: int | None,
    limit: int,
) -> list[dict]:
    ensure_permission(db, user, "CAN_VIEW_DEVELOPER_AUDIT")
    return list_audit_events(
        db,
        limit=limit,
        before_id=before_id,
        category=category,
        target_type=target_type,
        actor_id=actor_id,
    )


def profile_to_dict(profile: DeveloperProfile | None, user: User) -> dict:
    return {
        "user_id": user.id,
        "username": user.username,
        "display_name": profile.display_name if profile else None,
        "bio": profile.bio if profile else None,
        "timezone": profile.timezone if profile else None,
        "github_username": profile.github_username if profile else None,
        "availability": profile.availability if profile else "AVAILABLE",
        "created_at": profile.created_at if profile else None,
        "updated_at": profile.updated_at if profile else None,
    }


def get_profile(db: Session, *, user: User) -> dict:
    profile = db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == user.id))
    return profile_to_dict(profile, user)


def update_profile(db: Session, *, user: User, values: dict) -> dict:
    profile = db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == user.id))
    if not profile:
        profile = DeveloperProfile(user_id=user.id)
        db.add(profile)
    for key, value in values.items():
        setattr(profile, key, value)
    audit(db, user, "DEVELOPER_PROFILE_UPDATED", "DeveloperProfile", user.id)
    db.commit()
    db.refresh(profile)
    return profile_to_dict(profile, user)


def list_skills(db: Session) -> list[dict]:
    skills = db.scalars(select(Skill).order_by(Skill.name.asc())).all()
    return [
        {"id": item.id, "slug": item.slug, "name": item.name, "description": item.description, "category_id": item.category_id}
        for item in skills
    ]


def list_user_skills(db: Session, *, user_id: int) -> list[dict]:
    rows = db.execute(
        select(DeveloperSkill, Skill)
        .join(Skill, Skill.id == DeveloperSkill.skill_id)
        .where(DeveloperSkill.user_id == user_id)
        .order_by(Skill.name.asc())
    ).all()
    return [
        {"skill_id": level.skill_id, "slug": skill.slug, "name": skill.name, "level": level.level, "verified": level.verified}
        for level, skill in rows
    ]


def update_user_skill(db: Session, *, user: User, skill_id: int, level: int) -> dict:
    if not db.get(Skill, skill_id):
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    row = db.scalar(select(DeveloperSkill).where(DeveloperSkill.user_id == user.id, DeveloperSkill.skill_id == skill_id))
    if not row:
        row = DeveloperSkill(user_id=user.id, skill_id=skill_id, level=level)
        db.add(row)
    else:
        row.level = level
    audit(db, user, "DEVELOPER_SKILL_UPDATED", "Skill", skill_id, {"level": level})
    db.commit()
    return {"skill_id": row.skill_id, "level": row.level, "verified": row.verified}


def delete_user_skill(db: Session, *, user: User, skill_id: int) -> None:
    row = db.scalar(select(DeveloperSkill).where(DeveloperSkill.user_id == user.id, DeveloperSkill.skill_id == skill_id))
    if row:
        db.delete(row)
        audit(db, user, "DEVELOPER_SKILL_REMOVED", "Skill", skill_id)
        db.commit()


def create_skill_request(db: Session, *, user: User, skill_id: int, requested_level: int, message: str) -> dict:
    if not db.get(Skill, skill_id):
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    duplicate = db.scalar(select(SkillRequest).where(
        SkillRequest.user_id == user.id,
        SkillRequest.skill_id == skill_id,
        SkillRequest.status == SkillRequestStatus.PENDING.value,
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail="Für dieses Skill läuft bereits ein Antrag.")
    request = SkillRequest(user_id=user.id, skill_id=skill_id, requested_level=requested_level, message=message)
    db.add(request)
    db.flush()
    audit(db, user, "DEVELOPER_SKILL_REQUEST_CREATED", "SkillRequest", request.id, {"skill_id": skill_id})
    notify_roles(
        db,
        {Role.OWNER.value, Role.ADMIN.value},
        "SKILL_REQUEST",
        "Neuer Skill-Antrag",
        f"{user.username} hat einen Skill-Antrag eingereicht.",
        user.id,
        "SkillRequest",
        request.id,
    )
    db.commit()
    db.refresh(request)
    return {
        "id": request.id,
        "skill_id": request.skill_id,
        "requested_level": request.requested_level,
        "message": request.message,
        "status": request.status,
        "created_at": request.created_at,
    }


def list_skill_requests(db: Session, *, user: User, all_requests: bool) -> list[dict]:
    if all_requests:
        ensure_permission(db, user, "CAN_APPROVE_DEVELOPER_SKILLS")
        rows = db.execute(
            select(SkillRequest, Skill, User)
            .join(Skill, Skill.id == SkillRequest.skill_id)
            .join(User, User.id == SkillRequest.user_id)
            .order_by(SkillRequest.created_at.desc())
        ).all()
    else:
        rows = db.execute(
            select(SkillRequest, Skill, User)
            .join(Skill, Skill.id == SkillRequest.skill_id)
            .join(User, User.id == SkillRequest.user_id)
            .where(SkillRequest.user_id == user.id)
            .order_by(SkillRequest.created_at.desc())
        ).all()
    return [
        {
            "id": request.id,
            "skill_id": request.skill_id,
            "skill_name": skill.name,
            "user_id": request.user_id,
            "username": requested_by.username,
            "requested_level": request.requested_level,
            "message": request.message,
            "status": request.status,
            "reviewed_by_id": request.reviewed_by_id,
            "reviewed_at": request.reviewed_at,
            "created_at": request.created_at,
        }
        for request, skill, requested_by in rows
    ]


def decide_skill_request(db: Session, *, request_id: int, approved: bool, user: User) -> dict:
    ensure_permission(db, user, "CAN_APPROVE_DEVELOPER_SKILLS")
    request = db.get(SkillRequest, request_id)
    if not request:
        raise HTTPException(status_code=404, detail="Skill-Antrag nicht gefunden.")
    if request.user_id == user.id:
        raise HTTPException(status_code=403, detail="Eigene Skill-Anträge dürfen nicht selbst geprüft werden.")
    if request.status != SkillRequestStatus.PENDING.value:
        raise HTTPException(status_code=409, detail="Dieser Skill-Antrag wurde bereits bearbeitet.")
    request.status = SkillRequestStatus.APPROVED.value if approved else SkillRequestStatus.REJECTED.value
    request.reviewed_by_id = user.id
    request.reviewed_at = utcnow()
    if approved:
        skill = db.scalar(select(DeveloperSkill).where(DeveloperSkill.user_id == request.user_id, DeveloperSkill.skill_id == request.skill_id))
        if not skill:
            db.add(DeveloperSkill(user_id=request.user_id, skill_id=request.skill_id, level=request.requested_level, verified=True))
        else:
            skill.level = request.requested_level
            skill.verified = True
    audit(db, user, "DEVELOPER_SKILL_REQUEST_DECIDED", "SkillRequest", request.id, {"approved": approved})
    create_notification(
        db,
        request.user_id,
        "SKILL_DECISION",
        "Skill-Antrag bearbeitet",
        "Dein Skill-Antrag wurde freigegeben." if approved else "Dein Skill-Antrag wurde abgelehnt.",
        "SkillRequest",
        request.id,
    )
    db.commit()
    return {"id": request.id, "status": request.status, "reviewed_by_id": request.reviewed_by_id, "reviewed_at": request.reviewed_at}


def require_owner(user: User) -> None:
    if user.role != Role.OWNER.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nur der Owner darf diese Aktion ausführen.")


def permission_catalog(db: Session) -> list[dict]:
    return [
        {"code": item.code, "name": item.name, "description": item.description}
        for item in db.scalars(select(PermissionDefinition).order_by(PermissionDefinition.code.asc())).all()
    ]


def user_permissions(db: Session, *, user_id: int) -> list[dict]:
    grants = db.scalars(
        select(UserPermissionGrant)
        .where(UserPermissionGrant.user_id == user_id, UserPermissionGrant.revoked_at.is_(None))
        .order_by(UserPermissionGrant.created_at.desc())
    ).all()
    return [
        {"id": grant.id, "permission_code": grant.permission_code, "project_id": grant.project_id, "expires_at": grant.expires_at, "created_at": grant.created_at}
        for grant in grants
    ]


def list_permission_grants(db: Session, *, user: User) -> list[dict]:
    require_owner(user)
    rows = db.execute(select(UserPermissionGrant, User).join(User, User.id == UserPermissionGrant.user_id).order_by(UserPermissionGrant.created_at.desc())).all()
    return [
        {"id": grant.id, "user_id": grant.user_id, "username": target.username, "permission_code": grant.permission_code, "project_id": grant.project_id, "granted_by_id": grant.granted_by_id, "expires_at": grant.expires_at, "revoked_at": grant.revoked_at, "created_at": grant.created_at}
        for grant, target in rows
    ]


def grant_permission(db: Session, *, user: User, user_id: int, permission_code: str, project_id: int | None, expires_at: datetime | None) -> dict:
    require_owner(user)
    if not db.scalar(select(PermissionDefinition).where(PermissionDefinition.code == permission_code)):
        raise HTTPException(status_code=404, detail="Berechtigung nicht gefunden.")
    if not db.get(User, user_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    existing = db.scalar(select(UserPermissionGrant).where(
        UserPermissionGrant.user_id == user_id,
        UserPermissionGrant.permission_code == permission_code,
        UserPermissionGrant.project_id == project_id,
        UserPermissionGrant.revoked_at.is_(None),
    ))
    if existing:
        raise HTTPException(status_code=409, detail="Diese Berechtigung ist bereits vergeben.")
    grant = UserPermissionGrant(user_id=user_id, permission_code=permission_code, project_id=project_id, granted_by_id=user.id, expires_at=expires_at)
    db.add(grant)
    audit(db, user, "DEVELOPER_PERMISSION_GRANTED", "UserPermissionGrant", None, {"user_id": user_id, "permission_code": permission_code})
    db.commit()
    db.refresh(grant)
    return {"id": grant.id, "user_id": grant.user_id, "permission_code": grant.permission_code, "project_id": grant.project_id, "expires_at": grant.expires_at}


def revoke_permission(db: Session, *, user: User, grant_id: int) -> None:
    require_owner(user)
    grant = db.get(UserPermissionGrant, grant_id)
    if not grant or grant.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Aktive Berechtigung nicht gefunden.")
    grant.revoked_at = utcnow()
    audit(db, user, "DEVELOPER_PERMISSION_REVOKED", "UserPermissionGrant", grant.id, {"permission_code": grant.permission_code})
    db.commit()
