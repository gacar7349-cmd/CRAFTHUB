from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.db import get_db
from backend.app.developer.models import BugComment, BugHistory, BugReport, BugStatus

router = APIRouter(prefix="/api/v1/developer", tags=["developer"])

class BugCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=1, max_length=20000)
    stacktrace: str | None = Field(default=None, max_length=50000)
    project_id: int | None = None

class StatusUpdate(BaseModel):
    status: BugStatus

class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)

def serialize_bug(bug: BugReport, db: Session) -> dict:
    reporter = db.get(User, bug.reporter_id)
    assignee = db.get(User, bug.assignee_id) if bug.assignee_id else None
    return {"id": bug.id, "title": bug.title, "description": bug.description, "stacktrace": bug.stacktrace, "status": bug.status.value, "reporter_id": bug.reporter_id, "reporter": reporter.username if reporter else None, "assignee_id": bug.assignee_id, "assignee": assignee.username if assignee else None, "project_id": bug.project_id, "created_at": bug.created_at, "updated_at": bug.updated_at}

@router.post("/bugs", status_code=201)
def create_bug(payload: BugCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    bug = BugReport(title=payload.title, description=payload.description, stacktrace=payload.stacktrace, reporter_id=user.id, project_id=payload.project_id)
    db.add(bug); db.commit(); db.refresh(bug)
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="CREATED", to_status=BugStatus.OPEN.value)); db.commit()
    return serialize_bug(bug, db)

@router.get("/bugs")
def list_bugs(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return [serialize_bug(bug, db) for bug in db.scalars(select(BugReport).order_by(BugReport.updated_at.desc())).all()]

@router.get("/bugs/{bug_id}")
def get_bug(bug_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    bug = db.get(BugReport, bug_id)
    if not bug: raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    comments = db.scalars(select(BugComment).where(BugComment.bug_id == bug_id).order_by(BugComment.created_at.asc())).all()
    return {**serialize_bug(bug, db), "comments": [{"id": c.id, "author_id": c.author_id, "body": c.body, "created_at": c.created_at} for c in comments]}

@router.patch("/bugs/{bug_id}/status")
def update_status(bug_id: int, payload: StatusUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    bug = db.get(BugReport, bug_id)
    if not bug: raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    if user.role not in {"OWNER", "ADMIN", "DEVELOPER"} and bug.reporter_id != user.id: raise HTTPException(403, "Keine Berechtigung.")
    previous = bug.status.value; bug.status = payload.status
    db.add(BugHistory(bug_id=bug.id, actor_id=user.id, action="STATUS_CHANGED", from_status=previous, to_status=payload.status.value)); db.commit(); db.refresh(bug)
    return serialize_bug(bug, db)

@router.post("/bugs/{bug_id}/comments")
def add_comment(bug_id: int, payload: CommentCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not db.get(BugReport, bug_id): raise HTTPException(404, "Fehlerbericht nicht gefunden.")
    comment = BugComment(bug_id=bug_id, author_id=user.id, body=payload.body); db.add(comment); db.commit(); db.refresh(comment)
    return {"id": comment.id, "author_id": comment.author_id, "body": comment.body, "created_at": comment.created_at}
