import re
from collections.abc import Mapping
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import (
    is_adult_age_group,
    is_minor_age_group,
    requires_parent_contact_review,
    requires_parental_consent,
)
from backend.app.auth.models import User
from backend.app.core.audit import add_audit_log
from backend.app.files.models import StoredFile
from backend.app.notifications.service import create_notification
from backend.app.projects.access import can_view_project, is_project_admin, is_project_writer, project_role
from backend.app.projects.models import (
    Project,
    ProjectFile,
    ProjectInvitation,
    ProjectInvitationStatus,
    ProjectMember,
    ProjectRole,
    ProjectVisibility,
)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:70] or "project"


def serialize(project: Project, role: ProjectRole | None) -> dict:
    return {
        "id": project.id,
        "slug": project.slug,
        "name": project.name,
        "description": project.description,
        "visibility": project.visibility.value,
        "owner_id": project.owner_id,
        "role": role.value if role else None,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def require_project_admin(project: Project | None, role: ProjectRole | None) -> Project:
    if not project:
        raise HTTPException(404, "Projekt nicht gefunden.")
    if not is_project_admin(role):
        raise HTTPException(403, "Projekt-Administratorrechte erforderlich.")
    return project


def serialize_member(db: Session, member: ProjectMember) -> dict:
    user = db.get(User, member.user_id)
    return {
        "user_id": member.user_id,
        "username": user.username if user else None,
        "project_role": member.role.value,
        "created_at": member.created_at,
    }


def serialize_invitation(db: Session, invitation: ProjectInvitation) -> dict:
    project = db.get(Project, invitation.project_id)
    inviter = db.get(User, invitation.inviter_id)
    invitee = db.get(User, invitation.invitee_id)
    return {
        "id": invitation.id,
        "project_id": invitation.project_id,
        "project_name": project.name if project else None,
        "inviter_id": invitation.inviter_id,
        "inviter_username": inviter.username if inviter else None,
        "invitee_id": invitation.invitee_id,
        "invitee_username": invitee.username if invitee else None,
        "role": invitation.role.value,
        "status": invitation.status.value,
        "parent_review_status": invitation.parent_review_status,
        "parent_review_pending": invitation.parent_review_status == "PENDING",
        "created_at": invitation.created_at,
        "responded_at": invitation.responded_at,
    }


def create_project(db: Session, *, user: User, name: str, description: str, visibility: ProjectVisibility) -> dict:
    slug = slugify(name)
    base = slug
    index = 2
    while db.scalar(select(Project.id).where(Project.slug == slug)):
        slug = f"{base}-{index}"
        index += 1
    project = Project(slug=slug, name=name, description=description, visibility=visibility, owner_id=user.id)
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=user.id, role=ProjectRole.OWNER))
    db.commit()
    db.refresh(project)
    return serialize(project, ProjectRole.OWNER)


def list_projects(db: Session, *, user: User) -> list[dict]:
    projects = db.scalars(select(Project).order_by(Project.updated_at.desc())).all()
    result = []
    for project in projects:
        role = project_role(db, project.id, user.id)
        if can_view_project(project, role):
            result.append(serialize(project, role))
    return result


def list_invitations(db: Session, *, user: User) -> list[dict]:
    invitations = db.scalars(
        select(ProjectInvitation)
        .where(ProjectInvitation.invitee_id == user.id)
        .order_by(ProjectInvitation.created_at.desc())
    ).all()
    return [serialize_invitation(db, invitation) for invitation in invitations]


def accept_invitation(db: Session, *, invitation_id: int, user: User) -> dict:
    invitation = db.get(ProjectInvitation, invitation_id)
    if not invitation or invitation.invitee_id != user.id:
        raise HTTPException(404, "Einladung nicht gefunden.")
    if invitation.status != ProjectInvitationStatus.PENDING:
        raise HTTPException(409, "Diese Einladung wurde bereits bearbeitet.")
    inviter = db.get(User, invitation.inviter_id)
    if not inviter:
        raise HTTPException(409, "Der Einladende ist nicht mehr verfügbar.")
    if is_adult_age_group(inviter.age_group) and is_minor_age_group(user.age_group) and not requires_parental_consent(user.age_group):
        raise HTTPException(403, "Erwachsene dürfen 16- bis 17-Jährige nicht direkt in Projekte aufnehmen.")
    if requires_parent_contact_review(inviter.age_group, user.age_group) and invitation.parent_review_status != "APPROVED":
        raise HTTPException(409, "Diese Projekteinladung wartet zuerst auf die Elternfreigabe.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified:
        raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if db.scalar(select(ProjectMember.id).where(and_(ProjectMember.project_id == invitation.project_id, ProjectMember.user_id == user.id))):
        raise HTTPException(409, "Du bist bereits Projektmitglied.")
    invitation.status = ProjectInvitationStatus.ACCEPTED
    invitation.responded_at = datetime.now(timezone.utc)
    db.add(ProjectMember(project_id=invitation.project_id, user_id=user.id, role=invitation.role))
    add_audit_log(db, actor_id=user.id, action="PROJECT_INVITATION_ACCEPTED", target_type="Project", target_id=invitation.project_id, details={"invitation_id": invitation.id})
    create_notification(db, invitation.inviter_id, "PROJECT_INVITATION_ACCEPTED", "Projekteinladung angenommen", f"{user.username} hat die Einladung angenommen.", "Project", invitation.project_id)
    db.commit()
    return serialize_invitation(db, invitation)


def reject_invitation(db: Session, *, invitation_id: int, user: User) -> dict:
    invitation = db.get(ProjectInvitation, invitation_id)
    if not invitation or invitation.invitee_id != user.id:
        raise HTTPException(404, "Einladung nicht gefunden.")
    if invitation.status != ProjectInvitationStatus.PENDING:
        raise HTTPException(409, "Diese Einladung wurde bereits bearbeitet.")
    invitation.status = ProjectInvitationStatus.REJECTED
    invitation.responded_at = datetime.now(timezone.utc)
    add_audit_log(db, actor_id=user.id, action="PROJECT_INVITATION_REJECTED", target_type="Project", target_id=invitation.project_id, details={"invitation_id": invitation.id})
    db.commit()
    return serialize_invitation(db, invitation)


def get_project(db: Session, *, project_id: int, user: User) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Projekt nicht gefunden.")
    role = project_role(db, project.id, user.id)
    if not can_view_project(project, role):
        raise HTTPException(403, "Kein Zugriff auf dieses Projekt.")
    return serialize(project, role)


def update_project(db: Session, *, project_id: int, user: User, changes: Mapping[str, object]) -> dict:
    project = db.get(Project, project_id)
    role = project_role(db, project_id, user.id)
    require_project_admin(project, role)
    for key, value in changes.items():
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return serialize(project, role)


def add_member(db: Session, *, project_id: int, user: User, member_user_id: int, role: ProjectRole) -> dict:
    project = db.get(Project, project_id)
    project_role_value = project_role(db, project_id, user.id)
    require_project_admin(project, project_role_value)
    if role == ProjectRole.OWNER or member_user_id == project.owner_id:
        raise HTTPException(403, "Es gibt genau einen Projekt-Owner.")
    invitee = db.get(User, member_user_id)
    if not invitee or not invitee.is_active:
        raise HTTPException(404, "Benutzer nicht gefunden oder deaktiviert.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified:
        raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if is_adult_age_group(user.age_group) and is_minor_age_group(invitee.age_group) and not requires_parental_consent(invitee.age_group):
        raise HTTPException(403, "Erwachsene dürfen 16- bis 17-Jährige nicht direkt in Projekte aufnehmen.")
    if requires_parent_contact_review(user.age_group, invitee.age_group):
        raise HTTPException(409, "Diese Aufnahme benötigt zuerst eine Elternfreigabe. Verwende dafür eine Projekteinladung.")
    if db.scalar(select(ProjectMember.id).where(and_(ProjectMember.project_id == project_id, ProjectMember.user_id == member_user_id))):
        raise HTTPException(409, "Benutzer ist bereits Projektmitglied.")
    member = ProjectMember(project_id=project_id, user_id=member_user_id, role=role)
    db.add(member)
    add_audit_log(db, actor_id=user.id, action="PROJECT_MEMBER_ADDED", target_type="Project", target_id=project_id, details={"user_id": member_user_id, "role": role.value})
    create_notification(db, member_user_id, "PROJECT_MEMBER_ADDED", "Projektzugang erteilt", f"Du wurdest dem Projekt „{project.name}“ hinzugefügt.", "Project", project_id)
    db.commit()
    db.refresh(member)
    return serialize_member(db, member)


def create_invitation(db: Session, *, project_id: int, user: User, invitee_id: int, role: ProjectRole) -> dict:
    project = db.get(Project, project_id)
    project_role_value = project_role(db, project_id, user.id)
    require_project_admin(project, project_role_value)
    if role == ProjectRole.OWNER:
        raise HTTPException(403, "Es gibt genau einen Projekt-Owner.")
    invitee = db.get(User, invitee_id)
    if not invitee or not invitee.is_active:
        raise HTTPException(404, "Benutzer nicht gefunden oder deaktiviert.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified:
        raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if is_adult_age_group(user.age_group) and is_minor_age_group(invitee.age_group) and not requires_parental_consent(invitee.age_group):
        raise HTTPException(403, "Erwachsene dürfen 16- bis 17-Jährige nicht direkt in Projekte einladen.")
    if db.scalar(select(ProjectMember.id).where(and_(ProjectMember.project_id == project_id, ProjectMember.user_id == invitee_id))):
        raise HTTPException(409, "Benutzer ist bereits Projektmitglied.")
    if db.scalar(select(ProjectInvitation.id).where(and_(ProjectInvitation.project_id == project_id, ProjectInvitation.invitee_id == invitee_id, ProjectInvitation.status == ProjectInvitationStatus.PENDING))):
        raise HTTPException(409, "Für diesen Benutzer existiert bereits eine offene Einladung.")
    review_status = "PENDING" if requires_parent_contact_review(user.age_group, invitee.age_group) else "NOT_REQUIRED"
    invitation = ProjectInvitation(project_id=project_id, inviter_id=user.id, invitee_id=invitee_id, role=role, parent_review_status=review_status)
    db.add(invitation)
    db.flush()
    add_audit_log(db, actor_id=user.id, action="PROJECT_INVITATION_CREATED", target_type="Project", target_id=project_id, details={"invitation_id": invitation.id, "user_id": invitee_id, "role": role.value})
    create_notification(db, invitee_id, "PROJECT_INVITATION", "Neue Projekteinladung", f"Du wurdest in das Projekt „{project.name}“ eingeladen.", "ProjectInvitation", invitation.id)
    db.commit()
    db.refresh(invitation)
    return serialize_invitation(db, invitation)


def list_members(db: Session, *, project_id: int, user: User) -> list[dict]:
    project = db.get(Project, project_id)
    role = project_role(db, project_id, user.id)
    if not project:
        raise HTTPException(404, "Projekt nicht gefunden.")
    if not can_view_project(project, role):
        raise HTTPException(403, "Kein Zugriff auf dieses Projekt.")
    members = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project_id).order_by(ProjectMember.created_at.asc())).all()
    return [serialize_member(db, member) for member in members]


def update_member_role(db: Session, *, project_id: int, member_user_id: int, role: ProjectRole, user: User) -> dict:
    project = db.get(Project, project_id)
    project_role_value = project_role(db, project_id, user.id)
    require_project_admin(project, project_role_value)
    if member_user_id == project.owner_id or role == ProjectRole.OWNER:
        raise HTTPException(403, "Der Projekt-Owner kann nicht über diesen Weg geändert werden.")
    member = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == member_user_id))
    if not member:
        raise HTTPException(404, "Projektmitglied nicht gefunden.")
    member.role = role
    add_audit_log(db, actor_id=user.id, action="PROJECT_MEMBER_ROLE_CHANGED", target_type="Project", target_id=project_id, details={"user_id": member_user_id, "role": role.value})
    create_notification(db, member_user_id, "PROJECT_ROLE_CHANGED", "Projektrolle geändert", f"Deine Rolle im Projekt „{project.name}“ ist jetzt {role.value}.", "Project", project_id)
    db.commit()
    return serialize_member(db, member)


def remove_member(db: Session, *, project_id: int, member_user_id: int, user: User) -> None:
    project = db.get(Project, project_id)
    project_role_value = project_role(db, project_id, user.id)
    require_project_admin(project, project_role_value)
    if member_user_id == project.owner_id:
        raise HTTPException(403, "Der Projekt-Owner kann nicht entfernt werden.")
    member = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == member_user_id))
    if not member:
        raise HTTPException(404, "Projektmitglied nicht gefunden.")
    db.delete(member)
    add_audit_log(db, actor_id=user.id, action="PROJECT_MEMBER_REMOVED", target_type="Project", target_id=project_id, details={"user_id": member_user_id})
    create_notification(db, member_user_id, "PROJECT_MEMBER_REMOVED", "Projektzugang entfernt", f"Du wurdest aus dem Projekt „{project.name}“ entfernt.", "Project", project_id)
    db.commit()


def add_file(db: Session, *, project_id: int, file_id: int, user: User) -> dict:
    project = db.get(Project, project_id)
    role = project_role(db, project_id, user.id)
    if not project:
        raise HTTPException(404, "Projekt nicht gefunden.")
    if not is_project_writer(role):
        raise HTTPException(403, "Projektmitgliedschaft mit Schreibzugriff erforderlich.")
    file = db.get(StoredFile, file_id)
    if not file:
        raise HTTPException(404, "Datei nicht gefunden.")
    if db.scalar(select(ProjectFile.id).where(and_(ProjectFile.project_id == project_id, ProjectFile.file_id == file_id))):
        raise HTTPException(409, "Datei ist bereits verknüpft.")
    db.add(ProjectFile(project_id=project_id, file_id=file_id, added_by=user.id))
    db.commit()
    return {"status": "linked", "project_id": project_id, "file_id": file_id}
