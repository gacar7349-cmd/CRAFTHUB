"""Register the current CraftHub schema as the migration baseline.

The application still uses its existing additive ``create_all`` bootstrap in
development. Existing databases must be stamped with this revision before
future ALTER migrations are applied. This baseline intentionally performs no
destructive operation.
"""

from typing import Sequence, Union

from alembic import op
from backend.app.db import Base
from backend.app.auth.models import AuditLog, RegistrationRequest, User
from backend.app.developer.center_models import DeveloperProfile, DeveloperSkill, DeveloperTask, PermissionDefinition, Skill, SkillCategory, SkillRequest, TaskApproval, TaskAssignment, TaskComment, TaskHistory, UserPermissionGrant
from backend.app.developer.models import BugComment, BugHistory, BugReport
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, Conversation, ConversationMember, Message, MessageReaction, PinnedMessage
from backend.app.notifications.models import Notification
from backend.app.projects.models import Project, ProjectFile, ProjectInvitation, ProjectMember
from backend.app.social.models import Block, FriendRequest, Friendship

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotent baseline bootstrap for a fresh database. Existing databases
    # should be stamped instead; create_all never drops existing objects.
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    pass
