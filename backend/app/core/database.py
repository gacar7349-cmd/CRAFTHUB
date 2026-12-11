"""Database engine, session management and application bootstrap."""

from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.config import PROJECT_ROOT, get_settings


class Base(DeclarativeBase):
    pass


def _database_url() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return url


def _engine_options(url: str) -> dict:
    if not url.startswith("sqlite"):
        return {}
    options = {"connect_args": {"check_same_thread": False}}
    if url in {"sqlite://", "sqlite:///:memory:"}:
        options["poolclass"] = StaticPool
    return options


_resolved_database_url = _database_url()
engine = create_engine(_resolved_database_url, pool_pre_ping=True, **_engine_options(_resolved_database_url))
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _run_migrations() -> None:
    settings = get_settings()
    if settings.environment.lower() == "test" or _resolved_database_url in {"sqlite://", "sqlite:///:memory:"}:
        return
    from alembic import command
    from alembic.config import Config

    configuration = Config(str(PROJECT_ROOT / "alembic.ini"))
    configuration.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "alembic"))
    configuration.set_main_option("sqlalchemy.url", _resolved_database_url.replace("%", "%%"))
    command.upgrade(configuration, "head")


def init_db() -> None:
    from backend.app.auth.models import User
    from backend.app.auth.models import ParentAccessGrant, ParentAccount, ParentSession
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
    from backend.app.auth.security import email_lookup, hash_password

    Base.metadata.create_all(bind=engine)
    _run_migrations()
    with engine.begin() as connection:
        message_columns = {column["name"] for column in inspect(connection).get_columns("messages")}
        if "attachment_file_id" not in message_columns:
            connection.execute(text("ALTER TABLE messages ADD COLUMN attachment_file_id INTEGER REFERENCES files(id) ON DELETE SET NULL"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_messages_attachment_file_id ON messages (attachment_file_id)"))
        user_columns = {column["name"] for column in inspect(connection).get_columns("users")}
        for column_name, definition in {
            "birth_date": "DATE",
            "age_group": "VARCHAR(16) DEFAULT 'ADULT_18_PLUS'",
            "parental_consent_verified": "BOOLEAN DEFAULT FALSE",
        }.items():
            if column_name not in user_columns:
                connection.execute(text(f"ALTER TABLE users ADD COLUMN {column_name} {definition}"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_users_age_group ON users (age_group)"))

        registration_columns = {column["name"] for column in inspect(connection).get_columns("registration_requests")}
        for column_name, definition in {
            "birth_date": "DATE",
            "age_group": "VARCHAR(16) DEFAULT 'ADULT_18_PLUS'",
            "parent_email": "VARCHAR(320)",
            "parental_consent_token_hash": "VARCHAR(128)",
            "parental_consent_verified": "BOOLEAN DEFAULT FALSE",
            "parental_consent_at": "TIMESTAMP",
            "accepted_terms_at": "TIMESTAMP",
            "accepted_privacy_at": "TIMESTAMP",
            "accepted_youth_safety_at": "TIMESTAMP",
        }.items():
            if column_name not in registration_columns:
                connection.execute(text(f"ALTER TABLE registration_requests ADD COLUMN {column_name} {definition}"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_registration_requests_age_group ON registration_requests (age_group)"))
        connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_registration_requests_parental_consent_token_hash ON registration_requests (parental_consent_token_hash)"))
        grant_columns = {column["name"] for column in inspect(connection).get_columns("parent_access_grants")}
        if "parent_account_id" not in grant_columns:
            connection.execute(text("ALTER TABLE parent_access_grants ADD COLUMN parent_account_id INTEGER REFERENCES parent_accounts(id) ON DELETE SET NULL"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_parent_access_grants_parent_account_id ON parent_access_grants (parent_account_id)"))
        project_invitation_columns = {column["name"] for column in inspect(connection).get_columns("project_invitations")}
        if "parent_review_status" not in project_invitation_columns:
            connection.execute(text("ALTER TABLE project_invitations ADD COLUMN parent_review_status VARCHAR(16) DEFAULT 'NOT_REQUIRED'"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_project_invitations_parent_review_status ON project_invitations (parent_review_status)"))
        for table_name, index_name in (("friend_requests", "ix_friend_requests_parent_review_status"), ("chat_requests", "ix_chat_requests_parent_review_status")):
            columns = {column["name"] for column in inspect(connection).get_columns(table_name)}
            if "parent_review_status" not in columns:
                connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN parent_review_status VARCHAR(16) DEFAULT 'NOT_REQUIRED'"))
            connection.execute(text(f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} (parent_review_status)"))
    with SessionLocal() as db:
        seed_developer_center(db)
    settings = get_settings()
    if settings.owner_email and settings.owner_password:
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.role == "OWNER").order_by(User.id.asc()))
            if not owner:
                db.add(User(username="owner", email=settings.owner_email, password_hash=hash_password(settings.owner_password), role="OWNER", email_verified=True))
            else:
                target_email = settings.owner_email
                existing = db.scalar(select(User).where(func.lower(User.email) == email_lookup(target_email), User.id != owner.id))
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
