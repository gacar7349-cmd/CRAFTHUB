from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.social.service import (
    accept_friend_request,
    block_user,
    list_blocks,
    list_friend_requests,
    list_friends,
    reject_friend_request,
    remove_friend,
    search_users,
    send_friend_request,
    unblock_user,
)


router = APIRouter(prefix="/api/v1/social", tags=["social"])


@router.get("/users")
def search_social_users(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    return search_users(db, user_id=user.id, query_value=q)


@router.post("/friends/requests/{user_id}", status_code=201)
def create_friend_request(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return send_friend_request(db, user=user, target_id=user_id)


@router.get("/friends")
def get_friends(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_friends(db, user_id=user.id)


@router.get("/friends/requests")
def get_friend_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_friend_requests(db, user_id=user.id)


@router.post("/friends/requests/{request_id}/accept")
def accept_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return accept_friend_request(db, user=user, request_id=request_id)


@router.post("/friends/requests/{request_id}/reject")
def reject_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return reject_friend_request(db, user_id=user.id, request_id=request_id)


@router.delete("/friends/{friend_id}")
def delete_friend(friend_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return remove_friend(db, user_id=user.id, friend_id=friend_id)


@router.get("/blocks")
def get_blocks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list_blocks(db, user_id=user.id)


@router.post("/blocks/{user_id}")
def create_block(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return block_user(db, user_id=user.id, target_id=user_id)


@router.delete("/blocks/{user_id}")
def delete_block(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return unblock_user(db, user_id=user.id, target_id=user_id)
