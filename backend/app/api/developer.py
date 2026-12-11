
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.developer.bug_service import (
    add_comment as add_comment_service,
    create_bug as create_bug_service,
    delete_bug as delete_bug_service,
    delete_comment as delete_comment_service,
    get_bug as get_bug_service,
    list_bugs as list_bugs_service,
    update_bug as update_bug_service,
    update_status as update_status_service,
)
from backend.app.developer.models import BugStatus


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


@router.post("/bugs", status_code=201)
def create_bug(
    payload: BugCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return create_bug_service(
        db,
        user=user,
        title=payload.title,
        description=payload.description,
        stacktrace=payload.stacktrace,
        project_id=payload.project_id,
        assignee_id=payload.assignee_id,
    )


@router.get("/bugs")
def list_bugs(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    project_id: int | None = Query(default=None),
    bug_status: BugStatus | None = Query(default=None, alias="status"),
):
    return list_bugs_service(db, user=user, project_id=project_id, bug_status=bug_status)


@router.get("/bugs/{bug_id}")
def get_bug(
    bug_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return get_bug_service(db, bug_id=bug_id, user=user)


@router.patch("/bugs/{bug_id}")
def update_bug(
    bug_id: int,
    payload: BugUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return update_bug_service(
        db,
        bug_id=bug_id,
        user=user,
        changes=payload.model_dump(exclude_unset=True),
    )


@router.delete("/bugs/{bug_id}")
def delete_bug(
    bug_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return delete_bug_service(db, bug_id=bug_id, user=user)


@router.patch("/bugs/{bug_id}/status")
def update_status(
    bug_id: int,
    payload: StatusUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return update_status_service(db, bug_id=bug_id, status=payload.status, user=user)


@router.post("/bugs/{bug_id}/comments")
def add_comment(
    bug_id: int,
    payload: CommentCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return add_comment_service(db, bug_id=bug_id, user=user, body=payload.body)


@router.delete("/bugs/{bug_id}/comments/{comment_id}", status_code=204)
def delete_comment(
    bug_id: int,
    comment_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    delete_comment_service(db, bug_id=bug_id, comment_id=comment_id, user=user)
