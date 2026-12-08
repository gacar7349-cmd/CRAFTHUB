from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from backend.app.auth.models import Role, User
from backend.app.auth.security import read_session
from backend.app.db import get_db

def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    value = request.cookies.get("crafthub_session")
    user_id = read_session(value) if value else None
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentifizierung erforderlich.")
    return user

def admin_user(user: User = Depends(current_user)) -> User:
    if user.role not in {Role.OWNER.value, Role.ADMIN.value}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administratorrechte erforderlich.")
    return user

def require_roles(*roles: Role):
    allowed = {role.value for role in roles}
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unzureichende Berechtigung.")
        return user
    return dependency
