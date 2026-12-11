"""Shared project-role and project-access decisions."""

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.app.auth.permissions import has_permission
from backend.app.auth.models import User
from backend.app.projects.models import Project, ProjectMember, ProjectRole, ProjectVisibility


PROJECT_ADMIN_ROLES = frozenset({ProjectRole.OWNER, ProjectRole.ADMIN})
PROJECT_WRITE_ROLES = frozenset({ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER})


def project_role(db: Session, project_id: int, user_id: int) -> ProjectRole | None:
    project = db.get(Project, project_id)
    if project and project.owner_id == user_id:
        return ProjectRole.OWNER
    return db.scalar(
        select(ProjectMember.role).where(
            and_(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
        )
    )


def is_project_admin(role: ProjectRole | None) -> bool:
    return role in PROJECT_ADMIN_ROLES


def is_project_writer(role: ProjectRole | None) -> bool:
    return role in PROJECT_WRITE_ROLES


def can_view_project(project: Project, role: ProjectRole | None) -> bool:
    return project.visibility == ProjectVisibility.PUBLIC or role is not None


def can_manage_project_tasks(db: Session, user: User, project_id: int | None) -> bool:
    role = project_role(db, project_id, user.id) if project_id is not None else None
    return is_project_writer(role) or has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id)
