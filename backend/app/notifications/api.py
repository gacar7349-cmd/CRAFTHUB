from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.notifications.service import delete_notification as delete_notification_record
from backend.app.notifications.service import list_notifications as list_notification_records
from backend.app.notifications.service import mark_all_notifications_read, mark_notification_read, serialize_notification, unread_count as count_unread_notifications

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


@router.get("")
def list_notifications(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    unread_only: bool = Query(default=False, alias="unread"),
    limit: int = Query(default=50, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1),
) -> list[dict]:
    return list_notification_records(db, user.id, unread_only=unread_only, limit=limit, before_id=before_id)


@router.get("/unread-count")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return {"count": count_unread_notifications(db, user.id)}


@router.post("/{notification_id}/read")
def mark_read(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    notification = mark_notification_read(db, notification_id, user.id)
    if not notification:
        raise HTTPException(status_code=404, detail="Benachrichtigung nicht gefunden.")
    db.commit()
    return serialize_notification(notification)


@router.post("/read-all")
def mark_all_read(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    updated = mark_all_notifications_read(db, user.id)
    db.commit()
    return {"updated": updated}


@router.delete("/{notification_id}", status_code=204)
def delete_notification(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    if not delete_notification_record(db, notification_id, user.id):
        raise HTTPException(status_code=404, detail="Benachrichtigung nicht gefunden.")
    db.commit()
