
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user, require_roles
from backend.app.auth.models import Role, User
from backend.app.auth.permissions import has_permission
from backend.app.db import get_db
from backend.app.developer.models import (
    BugComment,
    BugHistory,
    BugReport,
    BugStatus,
)
from backend.app.projects.models import Project, ProjectMember, ProjectRole
from backend.app.notifications.service import create_notification


router = APIRouter(
    prefix="/api/v1/developer",
    tags=["developer"],
)


class BugCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=1, max_length=20000)
    stacktrace: str | None = Field(default=None, max_length=50000)
    project_id: int | None = None
    assignee_id: int | None = None


class StatusUpdate(BaseModel):
    status: BugStatus


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class BugUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, min_length=1, max_length=20000)
    stacktrace: str | None = Field(default=None, max_length=50000)
    project_id: int | None = None
    assignee_id: int | None = None


def project_role(db: Session, project_id: int, user_id: int) -> ProjectRole | None:
    project = db.get(Project, project_id)
    if project and project.owner_id == user_id:
        return ProjectRole.OWNER
    return db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id))


def can_view_bug(db: Session, bug: BugReport, user: User) -> bool:
    if user.role in {Role.OWNER.value, Role.ADMIN.value} or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        return True
    if user.id in {bug.reporter_id, bug.assignee_id}:
        return True
    return bool(bug.project_id and project_role(db, bug.project_id, user.id) is not None)


def can_manage_bug(db: Session, bug: BugReport, user: User) -> bool:
    if user.role in {Role.OWNER.value, Role.ADMIN.value} or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        return True
    if bug.project_id:
        return project_role(db, bug.project_id, user.id) in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER}
    return bug.reporter_id == user.id or bug.assignee_id == user.id


def validate_project_and_assignee(payload: BugCreate | BugUpdate, user: User, db: Session) -> None:
    if payload.project_id is not None:
        project = db.get(Project, payload.project_id)
        if not project:
            raise HTTPException(404, "Projekt nicht gefunden.")
        role = project_role(db, payload.project_id, user.id)
        if role not in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER} and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", payload.project_id):
            raise HTTPException(403, "Keine Developer-Berechtigung für dieses Projekt.")
    if payload.assignee_id is not None:
        assignee = db.get(User, payload.assignee_id)
        if not assignee or not assignee.is_active:
            raise HTTPException(404, "Zielnutzer nicht gefunden oder deaktiviert.")
        if assignee.role not in {Role.OWNER.value, Role.ADMIN.value, Role.DEVELOPER.value}:
            raise HTTPException(400, "Ein Bug kann nur einem Entwickler oder Administrator zugewiesen werden.")


def serialize_bug(bug: BugReport, db: Session) -> dict:
    reporter = db.get(User, bug.reporter_id)

    assignee = (
        db.get(User, bug.assignee_id)
        if bug.assignee_id
        else None
    )

    return {
        "id": bug.id,
        "title": bug.title,
        "description": bug.description,
        "stacktrace": bug.stacktrace,
        "status": bug.status.value,
        "reporter_id": bug.reporter_id,
        "reporter": reporter.username if reporter else None,
        "assignee_id": bug.assignee_id,
        "assignee": assignee.username if assignee else None,
        "project_id": bug.project_id,
        "created_at": bug.created_at,
        "updated_at": bug.updated_at,
    }


@router.post("/bugs", status_code=201)
def create_bug(
    payload: BugCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    validate_project_and_assignee(payload, user, db)
    bug = BugReport(
        title=payload.title,
        description=payload.description,
        stacktrace=payload.stacktrace,
        reporter_id=user.id,
        project_id=payload.project_id,
        assignee_id=payload.assignee_id,
    )

    db.add(bug)
    db.commit()
    db.refresh(bug)

    db.add(
        BugHistory(
            bug_id=bug.id,
            actor_id=user.id,
            action="CREATED",
            to_status=BugStatus.OPEN.value,
        )
    )

    if bug.assignee_id and bug.assignee_id != user.id:
        create_notification(db, bug.assignee_id, "BUG_ASSIGNED", "Bug zugewiesen", f"Dir wurde der Fehlerbericht „{bug.title}“ zugewiesen.", "BugReport", bug.id)

    db.commit()

    return serialize_bug(bug, db)


@router.get("/bugs")
def list_bugs(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    project_id: int | None = Query(default=None),
    bug_status: BugStatus | None = Query(default=None, alias="status"),
):
    query = select(BugReport).order_by(BugReport.updated_at.desc())
    if project_id is not None:
        query = query.where(BugReport.project_id == project_id)
    if bug_status is not None:
        query = query.where(BugReport.status == bug_status)
    return [serialize_bug(bug, db) for bug in db.scalars(query).all() if can_view_bug(db, bug, user)]


@router.get("/bugs/{bug_id}")
def get_bug(
    bug_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    bug = db.get(BugReport, bug_id)

    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")

    comments = db.scalars(
        select(BugComment)
        .where(BugComment.bug_id == bug_id)
        .order_by(BugComment.created_at.asc())
    ).all()

    return {
        **serialize_bug(bug, db),
        "comments": [
            {
                "id": c.id,
                "author_id": c.author_id,
                "author": db.get(User, c.author_id).username if db.get(User, c.author_id) else None,
                "body": c.body,
                "created_at": c.created_at,
            }
            for c in comments
        ],
        "history": [
            {
                "id": item.id,
                "actor_id": item.actor_id,
                "action": item.action,
                "from_status": item.from_status,
                "to_status": item.to_status,
                "created_at": item.created_at,
            }
            for item in db.scalars(select(BugHistory).where(BugHistory.bug_id == bug_id).order_by(BugHistory.created_at.asc())).all()
        ],
    }


@router.patch("/bugs/{bug_id}")
def update_bug(
    bug_id: int,
    payload: BugUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")
    changes = payload.model_dump(exclude_unset=True)
    if any(key in changes for key in {"assignee_id", "project_id"}) and user.role not in {Role.OWNER.value, Role.ADMIN.value} and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        raise HTTPException(403, "Nur Projektleiter oder berechtigte Teammitglieder dürfen Zuweisungen ändern.")
    validate_project_and_assignee(payload, user, db)
    for key, value in changes.items():
        setattr(bug, key, value)
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="UPDATED"))
    db.commit()
    db.refresh(bug)
    return serialize_bug(bug, db)


@router.delete("/bugs/{bug_id}")
def delete_bug(
    bug_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    bug = db.get(BugReport, bug_id)

    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")

    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")

    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="DELETED", from_status=bug.status.value))

    db.delete(bug)
    db.commit()

    return {
        "message": "Fehlerbericht wurde gelöscht.",
        "id": bug_id,
    }


@router.patch("/bugs/{bug_id}/status")
def update_status(
    bug_id: int,
    payload: StatusUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    bug = db.get(BugReport, bug_id)

    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")

    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")

    previous = bug.status.value
    bug.status = payload.status

    db.add(
        BugHistory(
            bug_id=bug.id,
            actor_id=user.id,
            action="STATUS_CHANGED",
            from_status=previous,
            to_status=payload.status.value,
        )
    )

    if bug.reporter_id != user.id:
        create_notification(db, bug.reporter_id, "BUG_STATUS", "Bugstatus geändert", f"Der Fehlerbericht „{bug.title}“ steht jetzt auf {payload.status.value}.", "BugReport", bug.id)

    db.commit()
    db.refresh(bug)

    return serialize_bug(bug, db)


@router.post("/bugs/{bug_id}/comments")
def add_comment(
    bug_id: int,
    payload: CommentCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")

    comment = BugComment(
        bug_id=bug_id,
        author_id=user.id,
        body=payload.body,
    )

    db.add(comment)
    recipients = {bug.reporter_id, bug.assignee_id}
    for recipient_id in recipients:
        if recipient_id and recipient_id != user.id:
            create_notification(db, recipient_id, "BUG_COMMENT", "Neuer Bug-Kommentar", f"Es gibt einen neuen Kommentar zu „{bug.title}“.", "BugReport", bug.id)
    db.commit()
    db.refresh(comment)

    return {
        "id": comment.id,
        "author_id": comment.author_id,
        "body": comment.body,
        "created_at": comment.created_at,
    }


@router.delete("/bugs/{bug_id}/comments/{comment_id}", status_code=204)
def delete_comment(
    bug_id: int,
    comment_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    bug = db.get(BugReport, bug_id)
    comment = db.get(BugComment, comment_id)
    if not bug or not comment or comment.bug_id != bug_id:
        raise HTTPException(404, "Kommentar nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")
    if comment.author_id != user.id and user.role not in {Role.OWNER.value, Role.ADMIN.value}:
        raise HTTPException(403, "Nur der Autor oder ein Administrator darf diesen Kommentar löschen.")
    db.delete(comment)
    db.commit()
