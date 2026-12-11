from collections.abc import Mapping

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.models import Role, User
from backend.app.auth.permissions import has_permission
from backend.app.auth.role_policy import is_platform_admin
from backend.app.developer.models import BugComment, BugHistory, BugReport, BugStatus
from backend.app.notifications.service import create_notification
from backend.app.projects.access import is_project_writer, project_role
from backend.app.projects.models import Project


def can_view_bug(db: Session, bug: BugReport, user: User) -> bool:
    if is_platform_admin(user) or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        return True
    if user.id in {bug.reporter_id, bug.assignee_id}:
        return True
    return bool(bug.project_id and project_role(db, bug.project_id, user.id) is not None)


def can_manage_bug(db: Session, bug: BugReport, user: User) -> bool:
    if is_platform_admin(user) or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        return True
    if bug.project_id:
        return is_project_writer(project_role(db, bug.project_id, user.id))
    return bug.reporter_id == user.id or bug.assignee_id == user.id


def validate_project_and_assignee(
    db: Session,
    *,
    user: User,
    project_id: int | None,
    assignee_id: int | None,
) -> None:
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project:
            raise HTTPException(404, "Projekt nicht gefunden.")
        role = project_role(db, project_id, user.id)
        if not is_project_writer(role) and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id):
            raise HTTPException(403, "Keine Developer-Berechtigung für dieses Projekt.")
    if assignee_id is not None:
        assignee = db.get(User, assignee_id)
        if not assignee or not assignee.is_active:
            raise HTTPException(404, "Zielnutzer nicht gefunden oder deaktiviert.")
        if assignee.role not in {Role.OWNER.value, Role.ADMIN.value, Role.DEVELOPER.value}:
            raise HTTPException(400, "Ein Bug kann nur einem Entwickler oder Administrator zugewiesen werden.")


def serialize_bug(bug: BugReport, db: Session) -> dict:
    reporter = db.get(User, bug.reporter_id)
    assignee = db.get(User, bug.assignee_id) if bug.assignee_id else None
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


def create_bug(
    db: Session,
    *,
    user: User,
    title: str,
    description: str,
    stacktrace: str | None,
    project_id: int | None,
    assignee_id: int | None,
) -> dict:
    validate_project_and_assignee(db, user=user, project_id=project_id, assignee_id=assignee_id)
    bug = BugReport(
        title=title,
        description=description,
        stacktrace=stacktrace,
        reporter_id=user.id,
        project_id=project_id,
        assignee_id=assignee_id,
    )
    db.add(bug)
    db.commit()
    db.refresh(bug)
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="CREATED", to_status=BugStatus.OPEN.value))
    if bug.assignee_id and bug.assignee_id != user.id:
        create_notification(
            db,
            bug.assignee_id,
            "BUG_ASSIGNED",
            "Bug zugewiesen",
            f"Dir wurde der Fehlerbericht „{bug.title}“ zugewiesen.",
            "BugReport",
            bug.id,
        )
    db.commit()
    return serialize_bug(bug, db)


def list_bugs(
    db: Session,
    *,
    user: User,
    project_id: int | None,
    bug_status: BugStatus | None,
) -> list[dict]:
    query = select(BugReport).order_by(BugReport.updated_at.desc())
    if project_id is not None:
        query = query.where(BugReport.project_id == project_id)
    if bug_status is not None:
        query = query.where(BugReport.status == bug_status)
    return [serialize_bug(bug, db) for bug in db.scalars(query).all() if can_view_bug(db, bug, user)]


def get_bug(db: Session, *, bug_id: int, user: User) -> dict:
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")
    comments = db.scalars(
        select(BugComment).where(BugComment.bug_id == bug_id).order_by(BugComment.created_at.asc())
    ).all()
    history = db.scalars(
        select(BugHistory).where(BugHistory.bug_id == bug_id).order_by(BugHistory.created_at.asc())
    ).all()
    return {
        **serialize_bug(bug, db),
        "comments": [
            {
                "id": comment.id,
                "author_id": comment.author_id,
                "author": (author.username if (author := db.get(User, comment.author_id)) else None),
                "body": comment.body,
                "created_at": comment.created_at,
            }
            for comment in comments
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
            for item in history
        ],
    }


def update_bug(
    db: Session,
    *,
    bug_id: int,
    user: User,
    changes: Mapping[str, object],
) -> dict:
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")
    if any(key in changes for key in {"assignee_id", "project_id"}) and not is_platform_admin(user) and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", bug.project_id):
        raise HTTPException(403, "Nur Projektleiter oder berechtigte Teammitglieder dürfen Zuweisungen ändern.")
    validate_project_and_assignee(
        db,
        user=user,
        project_id=changes.get("project_id", bug.project_id),
        assignee_id=changes.get("assignee_id", bug.assignee_id),
    )
    for key, value in changes.items():
        setattr(bug, key, value)
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="UPDATED"))
    db.commit()
    db.refresh(bug)
    return serialize_bug(bug, db)


def delete_bug(db: Session, *, bug_id: int, user: User) -> dict:
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="DELETED", from_status=bug.status.value))
    db.delete(bug)
    db.commit()
    return {"message": "Fehlerbericht wurde gelöscht.", "id": bug_id}


def update_status(db: Session, *, bug_id: int, status: BugStatus, user: User) -> dict:
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_manage_bug(db, bug, user):
        raise HTTPException(403, "Keine Berechtigung für diesen Fehlerbericht.")
    previous = bug.status.value
    bug.status = status
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="STATUS_CHANGED", from_status=previous, to_status=status.value))
    if bug.reporter_id != user.id:
        create_notification(
            db,
            bug.reporter_id,
            "BUG_STATUS",
            "Bugstatus geändert",
            f"Der Fehlerbericht „{bug.title}“ steht jetzt auf {status.value}.",
            "BugReport",
            bug.id,
        )
    db.commit()
    db.refresh(bug)
    return serialize_bug(bug, db)


def add_comment(db: Session, *, bug_id: int, user: User, body: str) -> dict:
    bug = db.get(BugReport, bug_id)
    if not bug:
        raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")
    comment = BugComment(bug_id=bug_id, author_id=user.id, body=body)
    db.add(comment)
    for recipient_id in {bug.reporter_id, bug.assignee_id}:
        if recipient_id and recipient_id != user.id:
            create_notification(
                db,
                recipient_id,
                "BUG_COMMENT",
                "Neuer Bug-Kommentar",
                f"Es gibt einen neuen Kommentar zu „{bug.title}“.",
                "BugReport",
                bug.id,
            )
    db.commit()
    db.refresh(comment)
    return {"id": comment.id, "author_id": comment.author_id, "body": comment.body, "created_at": comment.created_at}


def delete_comment(db: Session, *, bug_id: int, comment_id: int, user: User) -> None:
    bug = db.get(BugReport, bug_id)
    comment = db.get(BugComment, comment_id)
    if not bug or not comment or comment.bug_id != bug_id:
        raise HTTPException(404, "Kommentar nicht gefunden.")
    if not can_view_bug(db, bug, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Fehlerbericht.")
    if comment.author_id != user.id and not is_platform_admin(user):
        raise HTTPException(403, "Nur der Autor oder ein Administrator darf diesen Kommentar löschen.")
    db.delete(comment)
    db.commit()
