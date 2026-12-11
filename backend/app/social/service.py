"""Application services for friends, requests and block lists."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import requires_parental_consent
from backend.app.auth.models import User
from backend.app.auth.policy import incoming_direct_contact, outgoing_direct_contact
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship


def user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "parent_supervised": requires_parental_consent(user.age_group)}


def is_blocked(db: Session, first: int, second: int) -> bool:
    return db.scalar(
        select(Block.id).where(
            or_(
                and_(Block.blocker_id == first, Block.blocked_id == second),
                and_(Block.blocker_id == second, Block.blocked_id == first),
            )
        )
    ) is not None


def search_users(db: Session, *, user_id: int, query_value: str) -> list[dict]:
    query_value = query_value.strip()
    if len(query_value) < 2:
        return []
    query = select(User).where(User.is_active.is_(True), User.id != user_id)
    query = query.where(User.username.ilike("%" + query_value + "%"))
    users = db.scalars(query.order_by(User.username.asc()).limit(50)).all()
    return [user_view(item) for item in users if not is_blocked(db, user_id, item.id)]


def send_friend_request(db: Session, *, user: User, target_id: int) -> dict:
    target = db.get(User, target_id)
    if not target or not target.is_active or target.id == user.id:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    decision = outgoing_direct_contact(user.age_group, user.parental_consent_verified, target.age_group)
    if not decision.allowed:
        detail = "Die Elternfreigabe muss zuerst bestätigt werden." if decision.denial_code == "PARENTAL_CONSENT_REQUIRED" else "Dieser direkte Kontakt ist für diese Altersgruppe nicht freigegeben."
        raise HTTPException(403, detail)
    recent_requests = db.scalar(
        select(func.count(FriendRequest.id)).where(
            FriendRequest.sender_id == user.id,
            FriendRequest.created_at >= datetime.now(timezone.utc) - timedelta(minutes=10),
        )
    ) or 0
    if recent_requests >= 20:
        raise HTTPException(429, "Zu viele Kontaktanfragen. Bitte später erneut versuchen.")
    if is_blocked(db, user.id, target.id):
        raise HTTPException(403, "Freundschaft wegen einer Blockierung nicht möglich.")
    if db.scalar(select(Friendship.id).where(Friendship.user_id == user.id, Friendship.friend_id == target.id)):
        raise HTTPException(409, "Ihr seid bereits befreundet.")
    existing = db.scalar(select(FriendRequest).where(
        FriendRequest.status == FriendRequestStatus.PENDING,
        or_(
            and_(FriendRequest.sender_id == user.id, FriendRequest.receiver_id == target.id),
            and_(FriendRequest.sender_id == target.id, FriendRequest.receiver_id == user.id),
        ),
    ))
    if existing:
        raise HTTPException(409, "Es gibt bereits eine offene Anfrage.")
    review_status = "PENDING" if decision.parent_review_required else "NOT_REQUIRED"
    item = FriendRequest(sender_id=user.id, receiver_id=target.id, parent_review_status=review_status)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {
        "id": item.id,
        "status": item.status.value,
        "parent_review_pending": review_status == "PENDING",
        "parent_supervised": decision.target_parent_supervised,
        "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if decision.target_parent_supervised else None,
    }


def list_friends(db: Session, *, user_id: int) -> list[dict]:
    rows = db.scalars(select(Friendship).where(Friendship.user_id == user_id)).all()
    return [user_view(db.get(User, row.friend_id)) for row in rows]


def list_friend_requests(db: Session, *, user_id: int) -> list[dict]:
    rows = db.scalars(
        select(FriendRequest)
        .where(or_(FriendRequest.receiver_id == user_id, FriendRequest.sender_id == user_id))
        .order_by(FriendRequest.created_at.desc())
    ).all()
    return [{
        "id": row.id,
        "sender": user_view(db.get(User, row.sender_id)),
        "receiver": user_view(db.get(User, row.receiver_id)),
        "status": row.status.value,
        "parent_review_status": row.parent_review_status,
        "parent_review_pending": row.parent_review_status == "PENDING",
        "created_at": row.created_at,
    } for row in rows]


def accept_friend_request(db: Session, *, user: User, request_id: int) -> dict:
    item = db.get(FriendRequest, request_id)
    if not item or item.receiver_id != user.id or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Anfrage nicht gefunden.")
    sender = db.get(User, item.sender_id)
    if not sender:
        raise HTTPException(403, "Diese Kontaktanfrage ist nach den Jugendschutzregeln nicht zulässig.")
    decision = incoming_direct_contact(sender.age_group, user.age_group, user.parental_consent_verified)
    if not decision.allowed:
        detail = "Die Elternfreigabe muss zuerst bestätigt werden." if decision.denial_code == "PARENTAL_CONSENT_REQUIRED" else "Diese Kontaktanfrage ist nach den Jugendschutzregeln nicht zulässig."
        raise HTTPException(403, detail)
    if item.parent_review_status == "PENDING":
        raise HTTPException(409, "Diese Anfrage wartet zuerst auf die Elternfreigabe.")
    item.status = FriendRequestStatus.ACCEPTED
    db.add_all([
        Friendship(user_id=item.sender_id, friend_id=item.receiver_id),
        Friendship(user_id=item.receiver_id, friend_id=item.sender_id),
    ])
    db.commit()
    return {"status": "accepted"}


def reject_friend_request(db: Session, *, user_id: int, request_id: int) -> dict:
    item = db.get(FriendRequest, request_id)
    if not item or item.receiver_id != user_id or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Anfrage nicht gefunden.")
    item.status = FriendRequestStatus.REJECTED
    db.commit()
    return {"status": "rejected"}


def remove_friend(db: Session, *, user_id: int, friend_id: int) -> dict:
    db.query(Friendship).filter(or_(
        and_(Friendship.user_id == user_id, Friendship.friend_id == friend_id),
        and_(Friendship.user_id == friend_id, Friendship.friend_id == user_id),
    )).delete(synchronize_session=False)
    db.commit()
    return {"status": "removed"}


def list_blocks(db: Session, *, user_id: int) -> list[dict]:
    rows = db.scalars(select(Block).where(Block.blocker_id == user_id)).all()
    return [user_view(db.get(User, row.blocked_id)) for row in rows]


def block_user(db: Session, *, user_id: int, target_id: int) -> dict:
    target = db.get(User, target_id)
    if not target or target.id == user_id:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    if not db.scalar(select(Block.id).where(Block.blocker_id == user_id, Block.blocked_id == target.id)):
        db.add(Block(blocker_id=user_id, blocked_id=target.id))
        db.query(Friendship).filter(or_(
            and_(Friendship.user_id == user_id, Friendship.friend_id == target.id),
            and_(Friendship.user_id == target.id, Friendship.friend_id == user_id),
        )).delete(synchronize_session=False)
        db.commit()
    return {"status": "blocked"}


def unblock_user(db: Session, *, user_id: int, target_id: int) -> dict:
    db.query(Block).filter(Block.blocker_id == user_id, Block.blocked_id == target_id).delete(synchronize_session=False)
    db.commit()
    return {"status": "unblocked"}
