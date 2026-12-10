from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from backend.app.core.config import get_settings

class Base(DeclarativeBase):
    pass

def _database_url() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return url

engine = create_engine(_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

def init_db() -> None:
    from backend.app.auth.models import User
    from backend.app.messaging.models import Conversation, ConversationMember, ChatRequest, Message, MessageReaction, PinnedMessage
    from backend.app.files.models import StoredFile
    from backend.app.projects.models import Project, ProjectMember, ProjectFile, ProjectInvitation
    from backend.app.developer.models import BugReport, BugComment, BugHistory
    from backend.app.developer.center_models import (
        DeveloperProfile,
        DeveloperSkill,
        DeveloperTask,
        PermissionDefinition,
        Skill,
        SkillCategory,
        SkillRequest,
        TaskComment,
        TaskHistory,
        TaskApproval,
        TaskAssignment,
        UserPermissionGrant,
        Workspace,
        WorkspaceAccessGrant,
        RuntimeWorker,
        RuntimeWorkspaceLease,
    )
    from backend.app.social.models import FriendRequest, Friendship, Block
    from backend.app.notifications.models import Notification
    from backend.app.developer.seed import seed_developer_center
    from backend.app.auth.security import hash_password
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        message_columns = {column["name"] for column in inspect(connection).get_columns("messages")}
        if "attachment_file_id" not in message_columns:
            connection.execute(text("ALTER TABLE messages ADD COLUMN attachment_file_id INTEGER REFERENCES files(id) ON DELETE SET NULL"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_messages_attachment_file_id ON messages (attachment_file_id)"))
    with SessionLocal() as db:
        seed_developer_center(db)
    settings = get_settings()
    if settings.owner_email and settings.owner_password:
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.role == "OWNER").order_by(User.id.asc()))
            if not owner:
                db.add(User(username="owner", email=settings.owner_email.lower(), password_hash=hash_password(settings.owner_password), role="OWNER", email_verified=True))
            else:
                target_email = settings.owner_email.lower()
                existing = db.scalar(select(User).where(User.email == target_email, User.id != owner.id))
                if not existing:
                    owner.email = target_email
                    owner.password_hash = hash_password(settings.owner_password)
                    owner.email_verified = True
            db.commit()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
