import re
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.db import get_db
from backend.app.files.models import StoredFile
from backend.app.projects.models import Project, ProjectFile, ProjectMember, ProjectRole, ProjectVisibility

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

def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:70] or "project"

def project_role(db: Session, project_id: int, user_id: int) -> ProjectRole | None:
    project = db.get(Project, project_id)
    if project and project.owner_id == user_id: return ProjectRole.OWNER
    membership = db.scalar(select(ProjectMember.role).where(and_(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)))
    return membership

def can_view(project: Project, role: ProjectRole | None) -> bool:
    return project.visibility == ProjectVisibility.PUBLIC or role is not None

def serialize(project: Project, role: ProjectRole | None) -> dict:
    return {"id": project.id, "slug": project.slug, "name": project.name, "description": project.description, "visibility": project.visibility.value, "owner_id": project.owner_id, "role": role.value if role else None, "created_at": project.created_at, "updated_at": project.updated_at}

@router.post("", status_code=201)
def create_project(payload: ProjectCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    slug = slugify(payload.name)
    base = slug; index = 2
    while db.scalar(select(Project.id).where(Project.slug == slug)):
        slug = f"{base}-{index}"; index += 1
    project = Project(slug=slug, name=payload.name, description=payload.description, visibility=payload.visibility, owner_id=user.id)
    db.add(project); db.flush(); db.add(ProjectMember(project_id=project.id, user_id=user.id, role=ProjectRole.OWNER)); db.commit(); db.refresh(project)
    return serialize(project, ProjectRole.OWNER)

@router.get("")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    projects = db.scalars(select(Project).order_by(Project.updated_at.desc())).all()
    return [serialize(project, project_role(db, project.id, user.id)) for project in projects if can_view(project, project_role(db, project.id, user.id))]

@router.get("/{project_id}")
def get_project(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Projekt nicht gefunden.")
    role = project_role(db, project.id, user.id)
    if not can_view(project, role): raise HTTPException(403, "Kein Zugriff auf dieses Projekt.")
    return serialize(project, role)

@router.patch("/{project_id}")
def update_project(project_id: int, payload: ProjectUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    role = project_role(db, project_id, user.id)
    if not project: raise HTTPException(404, "Projekt nicht gefunden.")
    if role not in {ProjectRole.OWNER, ProjectRole.ADMIN}: raise HTTPException(403, "Projekt-Administratorrechte erforderlich.")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, key, value)
    db.commit(); db.refresh(project)
    return serialize(project, role)

@router.post("/{project_id}/members")
def add_member(project_id: int, payload: MemberUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = db.get(Project, project_id); role = project_role(db, project_id, user.id)
    if not project: raise HTTPException(404, "Projekt nicht gefunden.")
    if role not in {ProjectRole.OWNER, ProjectRole.ADMIN}: raise HTTPException(403, "Projekt-Administratorrechte erforderlich.")
    if not db.get(User, payload.user_id): raise HTTPException(404, "Benutzer nicht gefunden.")
    if db.scalar(select(ProjectMember.id).where(and_(ProjectMember.project_id == project_id, ProjectMember.user_id == payload.user_id))): raise HTTPException(409, "Benutzer ist bereits Projektmitglied.")
    if payload.role == ProjectRole.OWNER: raise HTTPException(403, "Es gibt genau einen Projekt-Owner.")
    db.add(ProjectMember(project_id=project_id, user_id=payload.user_id, role=payload.role)); db.commit()
    return {"status": "added", "project_id": project_id, "user_id": payload.user_id, "role": payload.role.value}

@router.post("/{project_id}/files/{file_id}")
def add_file(project_id: int, file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    role = project_role(db, project_id, user.id)
    file = db.get(StoredFile, file_id)
    if not file: raise HTTPException(404, "Datei nicht gefunden.")
    if role not in {ProjectRole.OWNER, ProjectRole.ADMIN, ProjectRole.DEVELOPER} and file.owner_id != user.id: raise HTTPException(403, "Keine Berechtigung.")
    if db.scalar(select(ProjectFile.id).where(and_(ProjectFile.project_id == project_id, ProjectFile.file_id == file_id))): raise HTTPException(409, "Datei ist bereits verknüpft.")
    db.add(ProjectFile(project_id=project_id, file_id=file_id, added_by=user.id)); db.commit()
    return {"status": "linked", "project_id": project_id, "file_id": file_id}
