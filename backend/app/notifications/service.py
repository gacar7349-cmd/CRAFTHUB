from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.auth.models import Role, User
from backend.app.notifications.models import Notification


def create_notification(
    db: Session,
    recipient_id: int,
    kind: str,
    title: str,
    body: str,
    target_type: str | None = None,
    target_id: int | str | None = None,
    *,
    deduplicate: bool = False,
) -> Notification:
    normalized_target_id = str(target_id) if target_id is not None else None
    if deduplicate:
        db.flush()
        existing = db.scalar(select(Notification).where(
            Notification.recipient_id == recipient_id,
            Notification.kind == kind,
            Notification.target_type == target_type,
            Notification.target_id == normalized_target_id,
            Notification.read_at.is_(None),
        ).order_by(Notification.id.desc()))
        if existing:
            return existing
    notification = Notification(
        recipient_id=recipient_id,
        kind=kind,
        title=title,
        body=body,
        target_type=target_type,
        target_id=normalized_target_id,
    )
    db.add(notification)
    return notification


def notify_roles(
    db: Session,
    roles: set[str],
    kind: str,
    title: str,
    body: str,
    exclude_user_id: int | None = None,
    target_type: str | None = None,
    target_id: int | str | None = None,
    *,
    deduplicate: bool = False,
) -> None:
    user_ids = db.scalars(select(User.id).where(User.role.in_(roles), User.is_active.is_(True))).all()
    for user_id in user_ids:
        if user_id != exclude_user_id:
            create_notification(db, user_id, kind, title, body, target_type, target_id, deduplicate=deduplicate)


def serialize_notification(notification: Notification) -> dict:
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


def list_notifications(
    db: Session,
    recipient_id: int,
    *,
    unread_only: bool = False,
    limit: int = 50,
    before_id: int | None = None,
) -> list[dict]:
    query = select(Notification).where(Notification.recipient_id == recipient_id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if before_id is not None:
        query = query.where(Notification.id < before_id)
    rows = db.scalars(query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)).all()
    return [serialize_notification(item) for item in rows]


def unread_count(db: Session, recipient_id: int) -> int:
    return db.scalar(select(func.count(Notification.id)).where(Notification.recipient_id == recipient_id, Notification.read_at.is_(None))) or 0


def mark_notification_read(db: Session, notification_id: int, recipient_id: int) -> Notification | None:
    notification = db.scalar(select(Notification).where(Notification.id == notification_id, Notification.recipient_id == recipient_id))
    if notification:
        notification.read_at = datetime.now(timezone.utc)
    return notification


def mark_all_notifications_read(db: Session, recipient_id: int) -> int:
    result = db.execute(update(Notification).where(Notification.recipient_id == recipient_id, Notification.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
    return result.rowcount or 0


def delete_notification(db: Session, notification_id: int, recipient_id: int) -> bool:
    notification = db.scalar(select(Notification).where(Notification.id == notification_id, Notification.recipient_id == recipient_id))
    if not notification:
        return False
    db.delete(notification)
    return True
