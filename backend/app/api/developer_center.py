from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.auth.models import User
from backend.app.auth.dependencies import current_user
from backend.app.core.database import get_db
from backend.app.developer.center_models import TaskStatus
from backend.app.developer.center_service import (
    create_skill_request as create_skill_request_service,
    decide_skill_request as decide_skill_request_service,
    delete_user_skill,
    get_profile as get_profile_service,
    grant_permission as grant_permission_service,
    list_permission_grants as list_permission_grants_service,
    list_skills as list_skills_service,
    list_skill_requests as list_skill_requests_service,
    list_user_skills,
    permission_catalog as permission_catalog_service,
    revoke_permission as revoke_permission_service,
    update_profile as update_profile_service,
    update_user_skill,
    user_permissions,
    developer_audit as developer_audit_service,
)
from backend.app.developer.task_service import (
    assignment_suggestions as assignment_suggestions_service,
    assign_task as assign_task_service,
    create_task as create_task_service,
    create_task_comment as create_task_comment_service,
    decide_task_approval as decide_task_approval_service,
    delete_task as delete_task_service,
    delete_task_comment as delete_task_comment_service,
    get_task as get_task_service,
    list_task_approvals as list_task_approvals_service,
    list_tasks as list_tasks_service,
    submit_task_review as submit_task_review_service,
    update_task as update_task_service,
    update_task_status as update_task_status_service,
)
router = APIRouter(prefix="/api/v1/developer-center", tags=["developer-center"])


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
    return assignment_suggestions_service(
        db,
        user=user,
        project_id=project_id,
        skill_id=skill_id,
        min_level=min_level,
        limit=limit,
    )


@router.get("/profile")
def get_profile(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return get_profile_service(db, user=user)


@router.patch("/profile")
def update_profile(payload: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return update_profile_service(db, user=user, values=payload.model_dump(exclude_unset=True))


@router.get("/skills")
def list_skills(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return list_skills_service(db)


@router.get("/skills/me")
def list_my_skills(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return list_user_skills(db, user_id=user.id)


@router.put("/skills/me")
def update_my_skill(payload: SkillLevelInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return update_user_skill(db, user=user, skill_id=payload.skill_id, level=payload.level)


@router.delete("/skills/me/{skill_id}", status_code=204)
def delete_my_skill(skill_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    delete_user_skill(db, user=user, skill_id=skill_id)


@router.post("/skill-requests", status_code=201)
def create_skill_request(payload: SkillRequestCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return create_skill_request_service(db, user=user, skill_id=payload.skill_id, requested_level=payload.requested_level, message=payload.message)


@router.get("/skill-requests")
def list_skill_requests(user: User = Depends(current_user), db: Session = Depends(get_db), all_requests: bool = Query(default=False, alias="all")) -> list[dict]:
    return list_skill_requests_service(db, user=user, all_requests=all_requests)


def decide_skill_request(request_id: int, approved: bool, user: User, db: Session) -> dict:
    return decide_skill_request_service(db, request_id=request_id, approved=approved, user=user)


@router.post("/skill-requests/{request_id}/approve")
def approve_skill_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_skill_request(request_id, True, user, db)


@router.post("/skill-requests/{request_id}/reject")
def reject_skill_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_skill_request(request_id, False, user, db)


@router.get("/permissions/catalog")
def permission_catalog(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return permission_catalog_service(db)


@router.get("/permissions/me")
def my_permissions(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return user_permissions(db, user_id=user.id)


@router.get("/permissions/grants")
def list_permission_grants(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return list_permission_grants_service(db, user=user)


@router.post("/permissions/grants", status_code=201)
def grant_permission(payload: PermissionGrantCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return grant_permission_service(db, user=user, user_id=payload.user_id, permission_code=payload.permission_code, project_id=payload.project_id, expires_at=payload.expires_at)


@router.delete("/permissions/grants/{grant_id}", status_code=204)
def revoke_permission(grant_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    revoke_permission_service(db, user=user, grant_id=grant_id)


@router.get("/tasks")
def list_tasks(user: User = Depends(current_user), db: Session = Depends(get_db), task_status: TaskStatus | None = Query(default=None, alias="status"), project_id: int | None = Query(default=None)) -> list[dict]:
    return list_tasks_service(db, user=user, task_status=task_status, project_id=project_id)


@router.post("/tasks", status_code=201)
def create_task(payload: TaskCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return create_task_service(db, user=user, title=payload.title, description=payload.description, priority=payload.priority, project_id=payload.project_id, assignee_id=payload.assignee_id, due_at=payload.due_at)


@router.get("/tasks/{task_id}")
def get_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return get_task_service(db, user=user, task_id=task_id)


@router.post("/tasks/{task_id}/comments", status_code=201)
def create_task_comment(task_id: int, payload: TaskCommentCreate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return create_task_comment_service(db, user=user, task_id=task_id, body=payload.body)


@router.delete("/tasks/{task_id}/comments/{comment_id}", status_code=204)
def delete_task_comment(task_id: int, comment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    delete_task_comment_service(db, user=user, task_id=task_id, comment_id=comment_id)


@router.get("/tasks/{task_id}/approvals")
def list_task_approvals(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return list_task_approvals_service(db, user=user, task_id=task_id)


@router.post("/tasks/{task_id}/submit-review")
def submit_task_review(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return submit_task_review_service(db, user=user, task_id=task_id)


def decide_task_approval(task_id: int, approval_id: int, approved: bool, payload: TaskApprovalDecision, user: User, db: Session) -> dict:
    return decide_task_approval_service(db, task_id=task_id, approval_id=approval_id, approved=approved, comment=payload.comment, user=user)


@router.post("/tasks/{task_id}/approvals/{approval_id}/approve")
def approve_task(task_id: int, approval_id: int, payload: TaskApprovalDecision, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_task_approval(task_id, approval_id, True, payload, user, db)


@router.post("/tasks/{task_id}/approvals/{approval_id}/reject")
def reject_task(task_id: int, approval_id: int, payload: TaskApprovalDecision, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return decide_task_approval(task_id, approval_id, False, payload, user, db)


@router.patch("/tasks/{task_id}/status")
def update_task_status(task_id: int, payload: TaskStatusInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return update_task_status_service(db, user=user, task_id=task_id, task_status=payload.status)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, payload: TaskUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return update_task_service(db, user=user, task_id=task_id, values=payload.model_dump(exclude_unset=True))


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    delete_task_service(db, user=user, task_id=task_id)


@router.post("/tasks/{task_id}/assign")
def assign_task(task_id: int, payload: TaskAssignmentInput, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return assign_task_service(db, user=user, task_id=task_id, assignee_id=payload.user_id)


@router.get("/audit")
def developer_audit(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    category: str | None = Query(default="DEVELOPER"),
    target_type: str | None = Query(default=None),
    actor_id: int | None = Query(default=None, ge=1),
    before_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    return developer_audit_service(
        db,
        user=user,
        category=category,
        target_type=target_type,
        actor_id=actor_id,
        before_id=before_id,
        limit=limit,
    )
