from sqlalchemy import select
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
) -> Notification:
    notification = Notification(
        recipient_id=recipient_id,
        kind=kind,
        title=title,
        body=body,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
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
) -> None:
    user_ids = db.scalars(select(User.id).where(User.role.in_(roles), User.is_active.is_(True))).all()
    for user_id in user_ids:
        if user_id != exclude_user_id:
            create_notification(db, user_id, kind, title, body, target_type, target_id)
