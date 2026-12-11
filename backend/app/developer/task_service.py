"""Application services for Developer Center tasks and reviews."""

import json

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth.models import Role, User
from backend.app.auth.permissions import ensure_permission, has_permission
from backend.app.core.audit import add_audit_log
from backend.app.developer.center_models import (
    DeveloperProfile,
    DeveloperSkill,
    DeveloperTask,
    Skill,
    TaskApproval,
    TaskApprovalStatus,
    TaskAssignment,
    TaskComment,
    TaskHistory,
    TaskStatus,
    utcnow,
)
from backend.app.notifications.service import create_notification, notify_roles
from backend.app.projects.access import is_project_writer, project_role
from backend.app.projects.models import Project


def audit(db: Session, actor: User, action: str, target_type: str, target_id: int | str | None, details: dict | None = None) -> None:
    add_audit_log(db, actor_id=actor.id, action=action, target_type=target_type, target_id=target_id, details=details)


def ensure_project_access(db: Session, user: User, project_id: int, *, write: bool = False) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Projekt nicht gefunden.")
    role = project_role(db, project_id, user.id)
    global_manager = has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id)
    if role is None and not global_manager:
        raise HTTPException(status_code=403, detail="Du bist kein Mitglied dieses Projekts.")
    if write and not is_project_writer(role) and not global_manager:
        raise HTTPException(status_code=403, detail="Deine Projektrolle darf Developer-Aufgaben nicht ändern.")
    return project


def assignment_suggestions(
    db: Session,
    *,
    user: User,
    project_id: int | None,
    skill_id: int | None,
    min_level: int,
    limit: int,
) -> list[dict]:
    ensure_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    if project_id is not None:
        ensure_project_access(db, user, project_id)
    if skill_id is not None and not db.get(Skill, skill_id):
        raise HTTPException(status_code=404, detail="Skill nicht gefunden.")
    candidates = db.scalars(
        select(User).where(
            User.is_active.is_(True),
            User.role.in_([Role.OWNER.value, Role.ADMIN.value, Role.DEVELOPER.value]),
        )
    ).all()
    result: list[dict] = []
    for candidate in candidates:
        if project_id is not None and not is_project_writer(project_role(db, project_id, candidate.id)):
            continue
        profile = db.scalar(select(DeveloperProfile).where(DeveloperProfile.user_id == candidate.id))
        availability = profile.availability if profile else "AVAILABLE"
        verified_level = 0
        if skill_id is not None:
            verified_level = db.scalar(
                select(DeveloperSkill.level).where(
                    DeveloperSkill.user_id == candidate.id,
                    DeveloperSkill.skill_id == skill_id,
                    DeveloperSkill.verified.is_(True),
                )
            ) or 0
        open_tasks = db.scalar(
            select(func.count(DeveloperTask.id)).where(
                DeveloperTask.assignee_id == candidate.id,
                DeveloperTask.status.not_in([TaskStatus.DONE.value]),
            )
        ) or 0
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
        result.append({
            "user_id": candidate.id,
            "username": candidate.username,
            "role": candidate.role,
            "availability": availability,
            "verified_skill_level": verified_level,
            "open_tasks": open_tasks,
            "score": max(score, 0),
            "eligible": eligible,
            "reasons": reasons,
        })
    result.sort(key=lambda item: (not item["eligible"], -item["score"], item["open_tasks"], item["username"].lower()))
    return result[:limit]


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


def can_access_task(db: Session, task: DeveloperTask, user: User, *, write: bool = False) -> bool:
    if user.role in {Role.OWNER.value, Role.ADMIN.value} or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", task.project_id):
        return True
    if user.id in {task.creator_id, task.assignee_id}:
        if not write:
            return True
        if not task.project_id:
            return True
    if task.project_id:
        role = project_role(db, task.project_id, user.id)
        return is_project_writer(role) if write else role is not None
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


def list_tasks(db: Session, *, user: User, task_status: TaskStatus | None, project_id: int | None) -> list[dict]:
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


def create_task(db: Session, *, user: User, title: str, description: str, priority: int, project_id: int | None, assignee_id: int | None, due_at) -> dict:
    if project_id:
        ensure_project_access(db, user, project_id, write=True)
    if assignee_id and assignee_id != user.id:
        ensure_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    if assignee_id and not db.get(User, assignee_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    task = DeveloperTask(creator_id=user.id, title=title, description=description, priority=priority, project_id=project_id, assignee_id=assignee_id, due_at=due_at)
    db.add(task)
    db.flush()
    if assignee_id:
        db.add(TaskAssignment(task_id=task.id, user_id=assignee_id, assigned_by_id=user.id))
        create_notification(db, assignee_id, "TASK_ASSIGNED", "Aufgabe zugewiesen", f"Dir wurde die Aufgabe „{task.title}“ zugewiesen.", "DeveloperTask", task.id)
    audit(db, user, "DEVELOPER_TASK_CREATED", "DeveloperTask", task.id)
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="CREATED", details=json.dumps({"status": task.status, "project_id": task.project_id})))
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


def get_task(db: Session, *, user: User, task_id: int) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    return task_detail_to_dict(task, db)


def create_task_comment(db: Session, *, user: User, task_id: int, body: str) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    comment = TaskComment(task_id=task.id, author_id=user.id, body=body)
    db.add(comment)
    db.flush()
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="COMMENT_ADDED", details=json.dumps({"comment_id": comment.id})))
    for recipient_id in {task.creator_id, task.assignee_id}:
        if recipient_id and recipient_id != user.id:
            create_notification(db, recipient_id, "TASK_COMMENT", "Neuer Aufgaben-Kommentar", f"Es gibt einen neuen Kommentar zu „{task.title}“.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(comment)
    return {"id": comment.id, "task_id": comment.task_id, "author_id": comment.author_id, "body": comment.body, "created_at": comment.created_at}


def delete_task_comment(db: Session, *, user: User, task_id: int, comment_id: int) -> None:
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


def list_task_approvals(db: Session, *, user: User, task_id: int) -> list[dict]:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user):
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese Aufgabe.")
    return [{"id": item.id, "requester_id": item.requester_id, "reviewer_id": item.reviewer_id, "status": item.status, "comment": item.comment, "created_at": item.created_at, "decided_at": item.decided_at} for item in db.scalars(select(TaskApproval).where(TaskApproval.task_id == task_id).order_by(TaskApproval.created_at.desc())).all()]


def submit_task_review(db: Session, *, user: User, task_id: int) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if not can_access_task(db, task, user, write=True):
        raise HTTPException(status_code=403, detail="Du darfst diese Aufgabe nicht zur Prüfung einreichen.")
    if task.status == TaskStatus.DONE.value:
        raise HTTPException(status_code=409, detail="Eine abgeschlossene Aufgabe kann nicht erneut eingereicht werden.")
    if db.scalar(select(TaskApproval).where(TaskApproval.task_id == task.id, TaskApproval.status == TaskApprovalStatus.PENDING.value)):
        raise HTTPException(status_code=409, detail="Für diese Aufgabe läuft bereits eine Prüfung.")
    approval = TaskApproval(task_id=task.id, requester_id=user.id)
    db.add(approval)
    db.flush()
    task.status = TaskStatus.REVIEW.value
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="SUBMITTED_FOR_REVIEW", details=json.dumps({"approval_id": approval.id})))
    notify_roles(db, {Role.OWNER.value, Role.ADMIN.value}, "TASK_REVIEW_REQUEST", "Aufgabe wartet auf Prüfung", f"Die Aufgabe „{task.title}“ wurde zur Prüfung eingereicht.", user.id, "DeveloperTask", task.id)
    db.commit()
    return {"id": approval.id, "task_id": task.id, "status": approval.status, "created_at": approval.created_at}


def decide_task_approval(db: Session, *, task_id: int, approval_id: int, approved: bool, comment: str, user: User) -> dict:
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
    approval.comment = comment
    approval.decided_at = utcnow()
    task.status = TaskStatus.DONE.value if approved else TaskStatus.IN_PROGRESS.value
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="REVIEW_APPROVED" if approved else "REVIEW_REJECTED", details=json.dumps({"approval_id": approval.id, "comment": comment})))
    create_notification(db, approval.requester_id, "TASK_REVIEW_DECISION", "Aufgabenprüfung abgeschlossen", f"Die Aufgabe „{task.title}“ wurde {'freigegeben' if approved else 'zurückgewiesen'}.", "DeveloperTask", task.id)
    db.commit()
    return {"id": approval.id, "task_id": task.id, "status": approval.status, "reviewer_id": approval.reviewer_id, "comment": approval.comment, "decided_at": approval.decided_at, "task_status": task.status}


def update_task_status(db: Session, *, user: User, task_id: int, task_status: TaskStatus) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if user.id not in {task.creator_id, task.assignee_id} and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        raise HTTPException(status_code=403, detail="Diese Aufgabe darfst du nicht ändern.")
    task.status = task_status.value
    audit(db, user, "DEVELOPER_TASK_STATUS_UPDATED", "DeveloperTask", task.id, {"status": task_status.value})
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="STATUS_CHANGED", details=json.dumps({"status": task_status.value})))
    if task.creator_id != user.id:
        create_notification(db, task.creator_id, "TASK_STATUS", "Aufgabenstatus geändert", f"Die Aufgabe „{task.title}“ steht jetzt auf {task_status.value}.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


def update_task(db: Session, *, user: User, task_id: int, values: dict) -> dict:
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if task.creator_id != user.id and not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS"):
        raise HTTPException(status_code=403, detail="Diese Aufgabe darfst du nicht bearbeiten.")
    for key, value in values.items():
        setattr(task, key, value)
    audit(db, user, "DEVELOPER_TASK_UPDATED", "DeveloperTask", task.id, values)
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="UPDATED", details=json.dumps(values, default=str)))
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)


def delete_task(db: Session, *, user: User, task_id: int) -> None:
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


def assign_task(db: Session, *, user: User, task_id: int, assignee_id: int) -> dict:
    ensure_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS")
    task = db.get(DeveloperTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Aufgabe nicht gefunden.")
    if task.project_id:
        ensure_project_access(db, user, task.project_id, write=True)
    if not db.get(User, assignee_id):
        raise HTTPException(status_code=404, detail="Zielnutzer nicht gefunden.")
    task.assignee_id = assignee_id
    db.add(TaskAssignment(task_id=task.id, user_id=assignee_id, assigned_by_id=user.id))
    audit(db, user, "DEVELOPER_TASK_ASSIGNED", "DeveloperTask", task.id, {"assignee_id": assignee_id})
    db.add(TaskHistory(task_id=task.id, actor_id=user.id, action="ASSIGNED", details=json.dumps({"assignee_id": assignee_id})))
    if assignee_id != user.id:
        create_notification(db, assignee_id, "TASK_ASSIGNED", "Aufgabe zugewiesen", f"Dir wurde die Aufgabe „{task.title}“ zugewiesen.", "DeveloperTask", task.id)
    db.commit()
    db.refresh(task)
    return task_to_dict(task, db)
