from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

from backend.app.auth.models import AuditLog, ParentAccessGrant, ParentAccount, ParentSession, RegistrationRequest, User, UserSession
from backend.app.db import Base
from backend.app.developer.center_models import (
    DeveloperProfile,
    DeveloperSkill,
    DeveloperTask,
    PermissionDefinition,
    Skill,
    SkillCategory,
    SkillRequest,
    TaskApproval,
    TaskAssignment,
    TaskComment,
    TaskHistory,
    UserPermissionGrant,
    Workspace,
    WorkspaceAccessGrant,
)
from backend.app.developer.models import BugComment, BugHistory, BugReport
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, Conversation, ConversationMember, Message, MessageReaction, PinnedMessage
from backend.app.notifications.models import Notification
from backend.app.projects.models import Project, ProjectFile, ProjectInvitation, ProjectMember
from backend.app.social.models import Block, FriendRequest, Friendship
from backend.app.core.config import get_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def database_url() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = database_url()
    connectable = engine_from_config(configuration, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True, compare_server_default=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
