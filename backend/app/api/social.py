from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.age import private_contact_forbidden, requires_parent_contact_review, requires_parental_consent
from backend.app.auth.models import User
from backend.app.db import get_db
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship

router = APIRouter(prefix="/api/v1/social", tags=["social"])

def user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "parent_supervised": requires_parental_consent(user.age_group)}

def is_blocked(db: Session, first: int, second: int) -> bool:
    return db.scalar(select(Block.id).where(or_(and_(Block.blocker_id == first, Block.blocked_id == second), and_(Block.blocker_id == second, Block.blocked_id == first)))) is not None

@router.get("/users")
def search_users(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    query_value = q.strip()
    if len(query_value) < 2:
        return []
    query = select(User).where(User.is_active.is_(True), User.id != user.id)
    query = query.where(User.username.ilike("%" + query_value + "%"))
    return [user_view(item) for item in db.scalars(query.order_by(User.username.asc()).limit(50)).all() if not is_blocked(db, user.id, item.id)]

@router.post("/friends/requests/{user_id}", status_code=201)
def send_friend_request(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target or not target.is_active or target.id == user.id: raise HTTPException(404, "Benutzer nicht gefunden.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified: raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if private_contact_forbidden(user.age_group, target.age_group): raise HTTPException(403, "Dieser direkte Kontakt ist für diese Altersgruppe nicht freigegeben.")
    recent_requests = db.scalar(select(func.count(FriendRequest.id)).where(FriendRequest.sender_id == user.id, FriendRequest.created_at >= datetime.now(timezone.utc) - timedelta(minutes=10))) or 0
    if recent_requests >= 20: raise HTTPException(429, "Zu viele Kontaktanfragen. Bitte später erneut versuchen.")
    if is_blocked(db, user.id, target.id): raise HTTPException(403, "Freundschaft wegen einer Blockierung nicht möglich.")
    if db.scalar(select(Friendship.id).where(Friendship.user_id == user.id, Friendship.friend_id == target.id)): raise HTTPException(409, "Ihr seid bereits befreundet.")
    existing = db.scalar(select(FriendRequest).where(FriendRequest.status == FriendRequestStatus.PENDING, or_(and_(FriendRequest.sender_id == user.id, FriendRequest.receiver_id == target.id), and_(FriendRequest.sender_id == target.id, FriendRequest.receiver_id == user.id))))
    if existing: raise HTTPException(409, "Es gibt bereits eine offene Anfrage.")
    review_status = "PENDING" if requires_parent_contact_review(user.age_group, target.age_group) else "NOT_REQUIRED"
    item = FriendRequest(sender_id=user.id, receiver_id=target.id, parent_review_status=review_status); db.add(item); db.commit(); db.refresh(item)
    return {"id": item.id, "status": item.status.value, "parent_review_pending": review_status == "PENDING", "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}

@router.get("/friends")
def friends(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Friendship).where(Friendship.user_id == user.id)).all()
    return [user_view(db.get(User, row.friend_id)) for row in rows]

@router.get("/friends/requests")
def friend_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(FriendRequest).where(or_(FriendRequest.receiver_id == user.id, FriendRequest.sender_id == user.id)).order_by(FriendRequest.created_at.desc())).all()
    return [{"id": row.id, "sender": user_view(db.get(User, row.sender_id)), "receiver": user_view(db.get(User, row.receiver_id)), "status": row.status.value, "parent_review_status": row.parent_review_status, "parent_review_pending": row.parent_review_status == "PENDING", "created_at": row.created_at} for row in rows]

@router.post("/friends/requests/{request_id}/accept")
def accept_friend_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.get(FriendRequest, request_id)
    if not item or item.receiver_id != user.id or item.status != FriendRequestStatus.PENDING: raise HTTPException(404, "Anfrage nicht gefunden.")
    sender = db.get(User, item.sender_id)
    if not sender or private_contact_forbidden(sender.age_group, user.age_group): raise HTTPException(403, "Diese Kontaktanfrage ist nach den Jugendschutzregeln nicht zulässig.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified: raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if item.parent_review_status == "PENDING": raise HTTPException(409, "Diese Anfrage wartet zuerst auf die Elternfreigabe.")
    item.status = FriendRequestStatus.ACCEPTED
    db.add_all([Friendship(user_id=item.sender_id, friend_id=item.receiver_id), Friendship(user_id=item.receiver_id, friend_id=item.sender_id)])
    db.commit(); return {"status": "accepted"}

@router.post("/friends/requests/{request_id}/reject")
def reject_friend_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.get(FriendRequest, request_id)
    if not item or item.receiver_id != user.id or item.status != FriendRequestStatus.PENDING: raise HTTPException(404, "Anfrage nicht gefunden.")
    item.status = FriendRequestStatus.REJECTED; db.commit(); return {"status": "rejected"}

@router.delete("/friends/{friend_id}")
def remove_friend(friend_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Friendship).filter(or_(and_(Friendship.user_id == user.id, Friendship.friend_id == friend_id), and_(Friendship.user_id == friend_id, Friendship.friend_id == user.id))).delete(synchronize_session=False)
    db.commit(); return {"status": "removed"}

@router.get("/blocks")
def blocks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Block).where(Block.blocker_id == user.id)).all()
    return [user_view(db.get(User, row.blocked_id)) for row in rows]

@router.post("/blocks/{user_id}")
def block_user(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target or target.id == user.id: raise HTTPException(404, "Benutzer nicht gefunden.")
    if not db.scalar(select(Block.id).where(Block.blocker_id == user.id, Block.blocked_id == target.id)):
        db.add(Block(blocker_id=user.id, blocked_id=target.id))
        db.query(Friendship).filter(or_(and_(Friendship.user_id == user.id, Friendship.friend_id == target.id), and_(Friendship.user_id == target.id, Friendship.friend_id == user.id))).delete(synchronize_session=False)
        db.commit()
    return {"status": "blocked"}

@router.delete("/blocks/{user_id}")
def unblock_user(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Block).filter(Block.blocker_id == user.id, Block.blocked_id == user_id).delete(synchronize_session=False); db.commit()
    return {"status": "unblocked"}
