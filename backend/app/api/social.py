from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.db import get_db
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship

router = APIRouter(prefix="/api/v1/social", tags=["social"])

def user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "email": user.email, "role": user.role, "is_active": user.is_active}

def is_blocked(db: Session, first: int, second: int) -> bool:
    return db.scalar(select(Block.id).where(or_(and_(Block.blocker_id == first, Block.blocked_id == second), and_(Block.blocker_id == second, Block.blocked_id == first)))) is not None

@router.get("/users")
def search_users(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(User).where(User.is_active.is_(True), User.id != user.id)
    if q.strip(): query = query.where(or_(User.username.ilike("%" + q.strip() + "%"), User.email.ilike("%" + q.strip() + "%")))
    return [user_view(item) for item in db.scalars(query.order_by(User.username.asc()).limit(50)).all()]

@router.post("/friends/requests/{user_id}", status_code=201)
def send_friend_request(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target or not target.is_active or target.id == user.id: raise HTTPException(404, "Benutzer nicht gefunden.")
    if is_blocked(db, user.id, target.id): raise HTTPException(403, "Freundschaft wegen einer Blockierung nicht möglich.")
    if db.scalar(select(Friendship.id).where(Friendship.user_id == user.id, Friendship.friend_id == target.id)): raise HTTPException(409, "Ihr seid bereits befreundet.")
    existing = db.scalar(select(FriendRequest).where(FriendRequest.status == FriendRequestStatus.PENDING, or_(and_(FriendRequest.sender_id == user.id, FriendRequest.receiver_id == target.id), and_(FriendRequest.sender_id == target.id, FriendRequest.receiver_id == user.id))))
    if existing: raise HTTPException(409, "Es gibt bereits eine offene Anfrage.")
    item = FriendRequest(sender_id=user.id, receiver_id=target.id); db.add(item); db.commit(); db.refresh(item)
    return {"id": item.id, "status": item.status.value}

@router.get("/friends")
def friends(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Friendship).where(Friendship.user_id == user.id)).all()
    return [user_view(db.get(User, row.friend_id)) for row in rows]

@router.get("/friends/requests")
def friend_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(FriendRequest).where(or_(FriendRequest.receiver_id == user.id, FriendRequest.sender_id == user.id)).order_by(FriendRequest.created_at.desc())).all()
    return [{"id": row.id, "sender": user_view(db.get(User, row.sender_id)), "receiver": user_view(db.get(User, row.receiver_id)), "status": row.status.value, "created_at": row.created_at} for row in rows]

@router.post("/friends/requests/{request_id}/accept")
def accept_friend_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.get(FriendRequest, request_id)
    if not item or item.receiver_id != user.id or item.status != FriendRequestStatus.PENDING: raise HTTPException(404, "Anfrage nicht gefunden.")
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
