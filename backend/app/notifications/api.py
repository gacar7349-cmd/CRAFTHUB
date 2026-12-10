from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.db import get_db
from backend.app.notifications.models import Notification

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def serialize(notification: Notification) -> dict:
    return {
        "id": notification.id,
        "kind": notification.kind,
        "title": notification.title,
        "body": notification.body,
        "target_type": notification.target_type,
        "target_id": notification.target_id,
        "read_at": notification.read_at,
        "created_at": notification.created_at,
    }


@router.get("")
def list_notifications(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    unread_only: bool = Query(default=False, alias="unread"),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    query = select(Notification).where(Notification.recipient_id == user.id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    query = query.order_by(Notification.created_at.desc()).limit(limit)
    return [serialize(item) for item in db.scalars(query).all()]


@router.get("/unread-count")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    count = db.scalar(select(func.count(Notification.id)).where(Notification.recipient_id == user.id, Notification.read_at.is_(None))) or 0
    return {"count": count}


@router.post("/{notification_id}/read")
def mark_read(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    notification = db.get(Notification, notification_id)
    if not notification or notification.recipient_id != user.id:
        raise HTTPException(status_code=404, detail="Benachrichtigung nicht gefunden.")
    notification.read_at = datetime.now(timezone.utc)
    db.commit()
    return serialize(notification)


@router.post("/read-all")
def mark_all_read(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    result = db.execute(update(Notification).where(Notification.recipient_id == user.id, Notification.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"updated": result.rowcount or 0}


@router.delete("/{notification_id}", status_code=204)
def delete_notification(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    notification = db.get(Notification, notification_id)
    if not notification or notification.recipient_id != user.id:
        raise HTTPException(status_code=404, detail="Benachrichtigung nicht gefunden.")
    db.delete(notification)
    db.commit()
