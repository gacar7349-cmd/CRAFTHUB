import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth.models import AuditLog, Role, User
from backend.app.auth.permissions import has_permission
from backend.app.auth.dependencies import current_user
from backend.app.db import get_db
from backend.app.developer.center_models import (
    DeveloperProfile,
    DeveloperSkill,
    DeveloperTask,
    PermissionDefinition,
    Skill,
    SkillRequest,
    SkillRequestStatus,
    TaskAssignment,
    TaskApproval,
    TaskApprovalStatus,
    TaskComment,
    TaskHistory,
    TaskStatus,
    UserPermissionGrant,
    utcnow,
)
from backend.app.projects.models import Project, ProjectMember, ProjectRole
from backend.app.notifications.service import create_notification, notify_roles

router = APIRouter(prefix="/api/v1/developer-center", tags=["developer-center"])


def require_owner(user: User) -> None:
    if user.role != Role.OWNER.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nur der Owner darf diese Aktion ausführen.")


def require_permission(db: Session, user: User, permission: str) -> None:
    if not has_permission(db, user, permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Berechtigung fehlt: {permission}")


def project_role(db: Session, project_id: int, user_id: int) -> ProjectRole | None:
    project = db.get(Project, project_id)
    if project and project.owner_id == user_id:
        return ProjectRole.OWNER
    return db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id))


def ensure_project_access(db: Session, user: User, project_id: int, write: bool = False) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projekt nicht gefunden.")
    role = project_role(db, project_id, user.id)
    global_manager = has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id)
    if role is None and not global_manager:
        raise HTTPException(status_code=403, detail="Du bist kein Mitglied dieses Projekts.")
    if write and role not in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER} and not global_manager:
        raise HTTPException(status_code=403, detail="Deine Projektrolle darf Developer-Aufgaben nicht ändern.")
    return project


def audit(db: Session, actor: User, action: str, target_type: str, target_id: int | str | None, details: dict | None = None) -> None:
    db.add(AuditLog(actor_id=actor.id, action=action, target_type=target_type, target_id=str(target_id) if target_id is not None else None, details=json.dumps(details or {}, ensure_ascii=False)))


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    bio: str | None = Field(default=None, max_length=4000)
    timezone: str | None = Field(default=None, max_length=64)
    github_username: str | None = Field(default=None, max_length=80)
    availability: str | None = Field(default=None, pattern=r"^(AVAILABLE|BUSY|AWAY)$")


class SkillLevelInput(BaseModel):
    skill_id: int
    level: int = Field(default=1, ge=1, le=5)


class SkillRequestCreate(BaseModel):
    skill_id: int
    requested_level: int = Field(default=1, ge=1, le=5)
    message: str = Field(default="", max_length=4000)


class PermissionGrantCreate(BaseModel):
    user_id: int
    permission_code: str = Field(min_length=3, max_length=80)
    project_id: int | None = None
    expires_at: datetime | None = None


class TaskCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(default="", max_length=12000)
    priority: int = Field(default=3, ge=1, le=5)
    project_id: int | None = None
    assignee_id: int | None = None
    due_at: datetime | None = None


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, max_length=12000)
    priority: int | None = Field(default=None, ge=1, le=5)
    project_id: int | None = None
    due_at: datetime | None = None


class TaskStatusInput(BaseModel):
    status: TaskStatus


class TaskAssignmentInput(BaseModel):
    user_id: int


class TaskCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class TaskApprovalDecision(BaseModel):
    comment: str = Field(default="", max_length=4000)


@router.get("/task-assignment-suggestions")
def task_assignment_suggestions(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    project_id: int | None = Query(default=None),
    skill_id: int | None = Query(default=None),
    min_level: int = Query(default=1, ge=1, le=5),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[dict]:
    require_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    if project_id is not None:
        ensure_project_access(db, user, project_id)
    requested_skill = db.get(Skill, skill_id) if skill_id is not None else None
    if skill_id is not None and not requested_skill:
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    candidates = db.scalars(select(User).where(User.is_active.is_(True), User.role.in_([Role.OWNER.value, Role.ADMIN.value, Role.DEVELOPER.value]))).all()
    result: list[dict] = []
    for candidate in candidates:
        if project_id is not None and project_role(db, project_id, candidate.id) not in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER}:
            continue
        profile = db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == candidate.id))
        availability = profile.availability if profile else "AVAILABLE"
        verified_level = 0
        if skill_id is not None:
            verified_level = db.scalar(select(DeveloperSkill.level).where(DeveloperSkill.user_id == candidate.id, DeveloperSkill.skill_id == skill_id, DeveloperSkill.verified.is_(True))) or 0
        open_tasks = db.scalar(select(func.count(DeveloperTask.id)).where(DeveloperTask.assignee_id == candidate.id, DeveloperTask.status.not_in([TaskStatus.DONE.value]))) or 0
        eligible = availability == "AVAILABLE" and (skill_id is None or verified_level >= min_level)
        score = 100 - min(open_tasks * 10, 50)
        reasons: list[str] = []
        if availability != "AVAILABLE":
            score -= 25
            reasons.append(f"Verfügbarkeit: {availability}")
        if skill_id is not None:
            if verified_level >= min_level:
                reasons.append(f"Bestätigtes Skill-Level {verified_level}/5")
            else:
                reasons.append(f"Skill-Level {verified_level}/5 unterschreitet {min_level}/5")
        reasons.append(f"{open_tasks} offene Aufgabe(n)")
        result.append({"user_id": candidate.id, "username": candidate.username, "role": candidate.role, "availability": availability, "verified_skill_level": verified_level, "open_tasks": open_tasks, "score": max(score, 0), "eligible": eligible, "reasons": reasons})
    result.sort(key=lambda item: (not item["eligible"], -item["score"], item["open_tasks"], item["username"].lower()))
    return result[:limit]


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


def task_to_dict(task: DeveloperTask, db: Session) -> dict:
    creator = db.get(User, task.creator_id)
    assignee = db.get(User, task.assignee_id) if task.assignee_id else None
    project = db.get(Project, task.project_id) if task.project_id else None
    return {
        "id": task.id,
        "project_id": task.project_id,
        "project": {"id": project.id, "name": project.name, "slug": project.slug} if project else None,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "creator": {"id": creator.id, "username": creator.username} if creator else None,
        "assignee": {"id": assignee.id, "username": assignee.username} if assignee else None,
        "due_at": task.due_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def can_access_task(db: Session, task: DeveloperTask, user: User, write: bool = False) -> bool:
    if user.role in {Role.OWNER.value, Role.ADMIN.value} or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", task.project_id):
        return True
    if user.id in {task.creator_id, task.assignee_id}:
        if not write:
            return True
        if not task.project_id:
            return True
    if task.project_id:
        role = project_role(db, task.project_id, user.id)
        return role in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER} if write else role is not None
    return False


def task_detail_to_dict(task: DeveloperTask, db: Session) -> dict:
    result = task_to_dict(task, db)
    comments = db.scalars(select(TaskComment).where(TaskComment.task_id == task.id).order_by(TaskComment.created_at.asc())).all()
    history = db.scalars(select(TaskHistory).where(TaskHistory.task_id == task.id).order_by(TaskHistory.created_at.asc())).all()
    approvals = db.scalars(select(TaskApproval).where(TaskApproval.task_id == task.id).order_by(TaskApproval.created_at.desc())).all()
    result["comments"] = [{"id": item.id, "author_id": item.author_id, "author": db.get(User, item.author_id).username if db.get(User, item.author_id) else None, "body": item.body, "created_at": item.created_at} for item in comments]
    result["history"] = [{"id": item.id, "actor_id": item.actor_id, "action": item.action, "details": item.details, "created_at": item.created_at} for item in history]
    result["approvals"] = [{"id": item.id, "requester_id": item.requester_id, "reviewer_id": item.reviewer_id, "status": item.status, "comment": item.comment, "created_at": item.created_at, "decided_at": item.decided_at} for item in approvals]
    return result


@router.get("/profile")
def get_profile(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return profile_to_dict(db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == user.id)), user)


@router.patch("/profile")
def update_profile(payload: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    profile = db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == user.id))
    if not profile:
        profile = DeveloperProfile(user_id=user.id)
        db.add(profile)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, key, value)
    audit(db, user, "DEVELOPER_PROFILE_UPDATED", "DeveloperProfile", user.id)
    db.commit()
    db.refresh(profile)
    return profile_to_dict(profile, user)


@router.get("/skills")
def list_skills(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    skills = db.scalars(select(Skill).order_by(Skill.name.asc())).all()
    return [{"id": item.id, "slug": item.slug, "name": item.name, "description": item.description, "category_id": item.category_id} for item in skills]


@router.get("/skills/me")
def list_my_skills(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(DeveloperSkill, Skill).join(Skill, Skill.id == DeveloperSkill.skill_id).where(DeveloperSkill.user_id == user.id).order_by(Skill.name.asc())).all()
    return [{"skill_id": level.skill_id, "slug": skill.slug, "name": skill.name, "level": level.level, "verified": level.verified} for level, skill in rows]


@router.put("/skills/me")
def update_my_skill(payload: SkillLevelInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if not db.get(Skill, payload.skill_id):
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    row = db.scalar(select(DeveloperSkill).where(DeveloperSkill.user_id == user.id, DeveloperSkill.skill_id == payload.skill_id))
    if not row:
        row = DeveloperSkill(user_id=user.id, skill_id=payload.skill_id, level=payload.level)
        db.add(row)
    else:
        row.level = payload.level
    audit(db, user, "DEVELOPER_SKILL_UPDATED", "Skill", payload.skill_id, {"level": payload.level})
    db.commit()
    return {"skill_id": row.skill_id, "level": row.level, "verified": row.verified}


@router.delete("/skills/me/{skill_id}", status_code=204)
def delete_my_skill(skill_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    row = db.scalar(select(DeveloperSkill).where(DeveloperSkill.user_id == user.id, DeveloperSkill.skill_id == skill_id))
    if row:
        db.delete(row)
        audit(db, user, "DEVELOPER_SKILL_REMOVED", "Skill", skill_id)
        db.commit()


@router.post("/skill-requests", status_code=201)
def create_skill_request(payload: SkillRequestCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if not db.get(Skill, payload.skill_id):
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    duplicate = db.scalar(select(SkillRequest).where(SkillRequest.user_id == user.id, SkillRequest.skill_id == payload.skill_id, SkillRequest.status == SkillRequestStatus.PENDING.value))
    if duplicate:
        raise HTTPException(status_code=409, detail="Für dieses Skill läuft bereits ein Antrag.")
    request = SkillRequest(user_id=user.id, skill_id=payload.skill_id, requested_level=payload.requested_level, message=payload.message)
    db.add(request)
    db.flush()
    audit(db, user, "DEVELOPER_SKILL_REQUEST_CREATED", "SkillRequest", request.id, {"skill_id": payload.skill_id})
    notify_roles(db, {Role.OWNER.value, Role.ADMIN.value}, "SKILL_REQUEST", "Neuer Skill-Antrag", f"{user.username} hat einen Skill-Antrag eingereicht.", user.id, "SkillRequest", request.id)
    db.commit()
    db.refresh(request)
    return {"id": request.id, "skill_id": request.skill_id, "requested_level": request.requested_level, "message": request.message, "status": request.status, "created_at": request.created_at}


@router.get("/skill-requests")
def list_skill_requests(user: User = Depends(current_user), db: Session = Depends(get_db), all_requests: bool = Query(default=False, alias="all")) -> list[dict]:
    if all_requests:
        require_permission(db, user, "CAN_APPROVE_DEVELOPER_SKILLS")
        rows = db.execute(select(SkillRequest, Skill, User).join(Skill, Skill.id == SkillRequest.skill_id).join(User, User.id == SkillRequest.user_id).order_by(SkillRequest.created_at.desc())).all()
    else:
        rows = db.execute(select(SkillRequest, Skill, User).join(Skill, Skill.id == SkillRequest.skill_id).join(User, User.id == SkillRequest.user_id).where(SkillRequest.user_id == user.id).order_by(SkillRequest.created_at.desc())).all()
    return [{"id": request.id, "skill_id": request.skill_id, "skill_name": skill.name, "user_id": request.user_id, "username": requested_by.username, "requested_level": request.requested_level, "message": request.message, "status": request.status, "reviewed_by_id": request.reviewed_by_id, "reviewed_at": request.reviewed_at, "created_at": request.created_at} for request, skill, requested_by in rows]


def decide_skill_request(request_id: int, approved: bool, user: User, db: Session) -> dict:
    require_permission(db, user, "CAN_APPROVE_DEVELOPER_SKILLS")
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
    create_notification(db, request.user_id, "SKILL_DECISION", "Skill-Antrag bearbeitet", "Dein Skill-Antrag wurde freigegeben." if approved else "Dein Skill-Antrag wurde abgelehnt.", "SkillRequest", request.id)
    db.commit()
    return {"id": request.id, "status": request.status, "reviewed_by_id": request.reviewed_by_id, "reviewed_at": request.reviewed_at}


@router.post("/skill-requests/{request_id}/approve")
def approve_skill_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_skill_request(request_id, True, user, db)


@router.post("/skill-requests/{request_id}/reject")
def reject_skill_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_skill_request(request_id, False, user, db)


@router.get("/permissions/catalog")
def permission_catalog(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return [{"code": item.code, "name": item.name, "description": item.description} for item in db.scalars(select(PermissionDefinition).order_by(PermissionDefinition.code.asc())).all()]


@router.get("/permissions/me")
def my_permissions(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    grants = db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == user.id, UserPermissionGrant.revoked_at.is_(None)).order_by(UserPermissionGrant.created_at.desc())).all()
    return [{"id": grant.id, "permission_code": grant.permission_code, "project_id": grant.project_id, "expires_at": grant.expires_at, "created_at": grant.created_at} for grant in grants]


@router.get("/permissions/grants")
def list_permission_grants(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    require_owner(user)
    rows = db.execute(select(UserPermissionGrant, User).join(User, User.id == UserPermissionGrant.user_id).order_by(UserPermissionGrant.created_at.desc())).all()
    return [{"id": grant.id, "user_id": grant.user_id, "username": target.username, "permission_code": grant.permission_code, "project_id": grant.project_id, "granted_by_id": grant.granted_by_id, "expires_at": grant.expires_at, "revoked_at": grant.revoked_at, "created_at": grant.created_at} for grant, target in rows]


@router.post("/permissions/grants", status_code=201)
def grant_permission(payload: PermissionGrantCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    require_owner(user)
    if not db.scalar(select(PermissionDefinition).where(PermissionDefinition.code == payload.permission_code)):
        raise HTTPException(status_code=404, detail="Berechtigung nicht gefunden.")
    if not db.get(User, payload.user_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    existing = db.scalar(select(UserPermissionGrant).where(UserPermissionGrant.user_id == payload.user_id, UserPermissionGrant.permission_code == payload.permission_code, UserPermissionGrant.project_id == payload.project_id, UserPermissionGrant.revoked_at.is_(None)))
    if existing:
        raise HTTPException(status_code=409, detail="Diese Berechtigung ist bereits vergeben.")
    grant = UserPermissionGrant(user_id=payload.user_id, permission_code=payload.permission_code, project_id=payload.project_id, granted_by_id=user.id, expires_at=payload.expires_at)
    db.add(grant)
    audit(db, user, "DEVELOPER_PERMISSION_GRANTED", "UserPermissionGrant", None, {"user_id": payload.user_id, "permission_code": payload.permission_code})
    db.commit()
    db.refresh(grant)
    return {"id": grant.id, "user_id": grant.user_id, "permission_code": grant.permission_code, "project_id": grant.project_id, "expires_at": grant.expires_at}


@router.delete("/permissions/grants/{grant_id}", status_code=204)
def revoke_permission(grant_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    require_owner(user)
    grant = db.get(UserPermissionGrant, grant_id)
    if not grant or grant.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Aktive Berechtigung nicht gefunden.")
    grant.revoked_at = utcnow()
    audit(db, user, "DEVELOPER_PERMISSION_REVOKED", "UserPermissionGrant", grant.id, {"permission_code": grant.permission_code})
    db.commit()


@router.get("/tasks")
def list_tasks(user: User = Depends(current_user), db: Session = Depends(get_db), task_status: TaskStatus | None = Query(default=None, alias="status"), project_id: int | None = Query(default=None)) -> list[dict]:
    query = select(DeveloperTask).order_by(DeveloperTask.updated_at.desc())
    if not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        query = query.where((DeveloperTask.creator_id == user.id) | (DeveloperTask.assignee_id == user.id))
    if task_status:
        query = query.where(DeveloperTask.status == task_status.value)
    if project_id is not None:
        ensure_project_access(db, user, project_id)
        query = query.where(DeveloperTask.project_id == project_id)
    tasks = db.scalars(query).all()
    if has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        tasks = [task for task in tasks if task.project_id is None or project_role(db, task.project_id, user.id) is not None or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", task.project_id)]
    return [task_to_dict(task, db) for task in tasks]


@router.post("/tasks", status_code=201)
def create_task(payload: TaskCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if payload.project_id:
        ensure_project_access(db, user, payload.project_id, write=True)
    if payload.assignee_id and payload.assignee_id != user.id:
        require_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    if payload.assignee_id and not db.get(User, payload.assignee_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    task = DeveloperTask(creator_id=user.id, title=payload.title, description=payload.description, priority=payload.priority, project_id=payload.project_id, assignee_id=payload.assignee_id, due_at=payload.due_at)
    db.add(task)
    db.flush()
    if payload.assignee_id:
        db.add(TaskAssignment(task_id=task.id, user_id=payload.assignee_id, assigned_by_id=user.id))
        create_notification(db, payload.assignee_id, "TASK_ASSIGNED", "Aufgabe zugewiesen", f"Dir wurde die Aufgabe „{task.title}“ zugewiesen.", "DeveloperTask", task.id)
    audit(db, user, "DEVELOPER_TASK_CREATED", "DeveloperTask", task.id)
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="CREATED", details=json.dumps({"status": task.status, "project_id": task.project_id})))
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


@router.get("/tasks/{task_id}")
def get_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    return task_detail_to_dict(task, db)


@router.post("/tasks/{task_id}/comments", status_code=201)
def create_task_comment(task_id: int, payload: TaskCommentCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    comment = TaskComment(task_id=task.id, author_id=user.id, body=payload.body)
    db.add(comment)
    db.flush()
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="COMMENT_ADDED", details=json.dumps({"comment_id": comment.id})))
    recipients = {task.creator_id, task.assignee_id}
    for recipient_id in recipients:
        if recipient_id and recipient_id != user.id:
            create_notification(db, recipient_id, "TASK_COMMENT", "Neuer Aufgaben-Kommentar", f"Es gibt einen neuen Kommentar zu „{task.title}“.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(comment)
    return {"id": comment.id, "task_id": comment.task_id, "author_id": comment.author_id, "body": comment.body, "created_at": comment.created_at}


@router.delete("/tasks/{task_id}/comments/{comment_id}", status_code=204)
def delete_task_comment(task_id: int, comment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    task = db.get(DeveloperTask, task_id)
    comment = db.get(TaskComment, comment_id)
    if not task or not comment or comment.task_id != task_id:
        raise HTTPException(status_code=404, detail="Kommentar nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    if comment.author_id != user.id and user.role not in {Role.OWNER.value, Role.ADMIN.value}:
        raise HTTPException(status_code=403, detail="Nur der Autor oder ein Administrator darf diesen Kommentar löschen.")
    db.delete(comment)
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="COMMENT_DELETED", details=json.dumps({"comment_id": comment_id})))
    db.commit()


@router.get("/tasks/{task_id}/approvals")
def list_task_approvals(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    return [{"id": item.id, "requester_id": item.requester_id, "reviewer_id": item.reviewer_id, "status": item.status, "comment": item.comment, "created_at": item.created_at, "decided_at": item.decided_at} for item in db.scalars(select(TaskApproval).where(TaskApproval.task_id == task_id).order_by(TaskApproval.created_at.desc())).all()]


@router.post("/tasks/{task_id}/submit-review")
def submit_task_review(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user, write=True):
        raise HTTPException(status_code=403, detail="Du darfst diese Aufgabe nicht zur Prüfung einreichen.")
    if task.status == TaskStatus.DONE.value:
        raise HTTPException(status_code=409, detail="Eine abgeschlossene Aufgabe kann nicht erneut eingereicht werden.")
    pending = db.scalar(select(TaskApproval).where(TaskApproval.task_id == task.id, TaskApproval.status == TaskApprovalStatus.PENDING.value))
    if pending:
        raise HTTPException(status_code=409, detail="Für diese Aufgabe läuft bereits eine Prüfung.")
    approval = TaskApproval(task_id=task.id, requester_id=user.id)
    db.add(approval)
    db.flush()
    task.status = TaskStatus.REVIEW.value
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="SUBMITTED_FOR_REVIEW", details=json.dumps({"approval_id": approval.id})))
    notify_roles(db, {Role.OWNER.value, Role.ADMIN.value}, "TASK_REVIEW_REQUEST", "Aufgabe wartet auf Prüfung", f"Die Aufgabe „{task.title}“ wurde zur Prüfung eingereicht.", user.id, "DeveloperTask", task.id)
    db.commit()
    return {"id": approval.id, "task_id": task.id, "status": approval.status, "created_at": approval.created_at}


def decide_task_approval(task_id: int, approval_id: int, approved: bool, payload: TaskApprovalDecision, user: User, db: Session) -> dict:
    task = db.get(DeveloperTask, task_id)
    approval = db.get(TaskApproval, approval_id)
    if not task or not approval or approval.task_id != task_id:
        raise HTTPException(status_code=404, detail="Prüfantrag nicht gefunden.")
    if not has_permission(db, user, "CAN_APPROVE_DEVELOPER_TASKS", task.project_id):
        raise HTTPException(status_code=403, detail="Aufgaben-Reviewer-Berechtigung erforderlich.")
    if approval.requester_id == user.id:
        raise HTTPException(status_code=403, detail="Eigene Aufgaben dürfen nicht selbst freigegeben werden.")
    if approval.status != TaskApprovalStatus.PENDING.value:
        raise HTTPException(status_code=409, detail="Dieser Prüfantrag wurde bereits bearbeitet.")
    approval.status = TaskApprovalStatus.APPROVED.value if approved else TaskApprovalStatus.REJECTED.value
    approval.reviewer_id = user.id
    approval.comment = payload.comment
    approval.decided_at = utcnow()
    task.status = TaskStatus.DONE.value if approved else TaskStatus.IN_PROGRESS.value
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="REVIEW_APPROVED" if approved else "REVIEW_REJECTED", details=json.dumps({"approval_id": approval.id, "comment": payload.comment})))
    create_notification(db, approval.requester_id, "TASK_REVIEW_DECISION", "Aufgabenprüfung abgeschlossen", f"Die Aufgabe „{task.title}“ wurde {'freigegeben' if approved else 'zurückgewiesen'}.", "DeveloperTask", task.id)
    db.commit()
    return {"id": approval.id, "task_id": task.id, "status": approval.status, "reviewer_id": approval.reviewer_id, "comment": approval.comment, "decided_at": approval.decided_at, "task_status": task.status}


@router.post("/tasks/{task_id}/approvals/{approval_id}/approve")
def approve_task(task_id: int, approval_id: int, payload: TaskApprovalDecision, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_task_approval(task_id, approval_id, True, payload, user, db)


@router.post("/tasks/{task_id}/approvals/{approval_id}/reject")
def reject_task(task_id: int, approval_id: int, payload: TaskApprovalDecision, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_task_approval(task_id, approval_id, False, payload, user, db)


@router.patch("/tasks/{task_id}/status")
def update_task_status(task_id: int, payload: TaskStatusInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if user.id not in {task.creator_id, task.assignee_id} and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        raise HTTPException(status_code=403, detail="Diese Aufgabe darfst du nicht ändern.")
    task.status = payload.status.value
    audit(db, user, "DEVELOPER_TASK_STATUS_UPDATED", "DeveloperTask", task.id, {"status": payload.status.value})
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="STATUS_CHANGED", details=json.dumps({"status": payload.status.value})))
    if task.creator_id != user.id:
        create_notification(db, task.creator_id, "TASK_STATUS", "Aufgabenstatus geändert", f"Die Aufgabe „{task.title}“ steht jetzt auf {payload.status.value}.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, payload: TaskUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if task.creator_id != user.id and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        raise HTTPException(status_code=403, detail="Diese Aufgabe darfst du nicht bearbeiten.")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(task, key, value)
    audit(db, user, "DEVELOPER_TASK_UPDATED", "DeveloperTask", task.id, payload.model_dump(exclude_unset=True))
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="UPDATED", details=json.dumps(payload.model_dump(exclude_unset=True), default=str)))
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if task.creator_id != user.id and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        raise HTTPException(status_code=403, detail="Diese Aufgabe darfst du nicht löschen.")
    audit(db, user, "DEVELOPER_TASK_DELETED", "DeveloperTask", task.id)
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="DELETED"))
    db.delete(task)
    db.commit()


@router.post("/tasks/{task_id}/assign")
def assign_task(task_id: int, payload: TaskAssignmentInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    require_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if not db.get(User, payload.user_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    task.assignee_id = payload.user_id
    db.add(TaskAssignment(task_id=task.id, user_id=payload.user_id, assigned_by_id=user.id))
    audit(db, user, "DEVELOPER_TASK_ASSIGNED", "DeveloperTask", task.id, {"assignee_id": payload.user_id})
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="ASSIGNED", details=json.dumps({"assignee_id": payload.user_id})))
    if payload.user_id != user.id:
        create_notification(db, payload.user_id, "TASK_ASSIGNED", "Aufgabe zugewiesen", f"Dir wurde die Aufgabe „{task.title}“ zugewiesen.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


@router.get("/audit")
def developer_audit(user: User = Depends(current_user), db: Session = Depends(get_db), limit: int = Query(default=100, ge=1, le=500)) -> list[dict]:
    require_permission(db, user, "CAN_VIEW_DEVELOPER_AUDIT")
    rows = db.scalars(select(AuditLog).where(AuditLog.action.like("DEVELOPER_%")).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return [{"id": row.id, "actor_id": row.actor_id, "action": row.action, "target_type": row.target_type, "target_id": row.target_id, "details": row.details, "created_at": row.created_at} for row in rows]
