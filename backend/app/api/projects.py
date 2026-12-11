from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.projects.models import ProjectRole, ProjectVisibility
from backend.app.projects.service import (
    accept_invitation as accept_invitation_service,
    add_file as add_file_service,
    add_member as add_member_service,
    create_invitation as create_invitation_service,
    create_project as create_project_service,
    get_project as get_project_service,
    list_invitations as list_invitations_service,
    list_members as list_members_service,
    list_projects as list_projects_service,
    reject_invitation as reject_invitation_service,
    remove_member as remove_member_service,
    update_member_role as update_member_role_service,
    update_project as update_project_service,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])

class ProjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=10000)
    visibility: ProjectVisibility = ProjectVisibility.PRIVATE

class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=10000)
    visibility: ProjectVisibility | None = None

class MemberUpdate(BaseModel):
    user_id: int
    role: ProjectRole = ProjectRole.VIEWER


class MemberRoleUpdate(BaseModel):
    role: ProjectRole


class InvitationCreate(BaseModel):
    user_id: int
    role: ProjectRole = ProjectRole.DEVELOPER

@router.post("", status_code=201)
def create_project(payload: ProjectCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return create_project_service(db, user=user, name=payload.name, description=payload.description, visibility=payload.visibility)

@router.get("")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_projects_service(db, user=user)


@router.get("/invitations")
def list_invitations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_invitations_service(db, user=user)


@router.post("/invitations/{invitation_id}/accept")
def accept_invitation(invitation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return accept_invitation_service(db, invitation_id=invitation_id, user=user)


@router.post("/invitations/{invitation_id}/reject")
def reject_invitation(invitation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reject_invitation_service(db, invitation_id=invitation_id, user=user)

@router.get("/{project_id}")
def get_project(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return get_project_service(db, project_id=project_id, user=user)

@router.patch("/{project_id}")
def update_project(project_id: int, payload: ProjectUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return update_project_service(db, project_id=project_id, user=user, changes=payload.model_dump(exclude_unset=True))

@router.post("/{project_id}/members")
def add_member(project_id: int, payload: MemberUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return add_member_service(db, project_id=project_id, user=user, member_user_id=payload.user_id, role=payload.role)


@router.post("/{project_id}/invitations", status_code=201)
def create_invitation(project_id: int, payload: InvitationCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return create_invitation_service(db, project_id=project_id, user=user, invitee_id=payload.user_id, role=payload.role)


@router.get("/{project_id}/members")
def list_members(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_members_service(db, project_id=project_id, user=user)


@router.patch("/{project_id}/members/{member_user_id}")
def update_member_role(project_id: int, member_user_id: int, payload: MemberRoleUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return update_member_role_service(db, project_id=project_id, member_user_id=member_user_id, role=payload.role, user=user)


@router.delete("/{project_id}/members/{member_user_id}", status_code=204)
def remove_member(project_id: int, member_user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    remove_member_service(db, project_id=project_id, member_user_id=member_user_id, user=user)

@router.post("/{project_id}/files/{file_id}")
def add_file(project_id: int, file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return add_file_service(db, project_id=project_id, file_id=file_id, user=user)
