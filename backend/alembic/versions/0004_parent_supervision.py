"""Add separate, read-only parent supervision sessions."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_parent_supervision"
down_revision: Union[str, None] = "0003_youth_protection"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table_name, index_name in (("friend_requests", "ix_friend_requests_parent_review_status"), ("chat_requests", "ix_chat_requests_parent_review_status")):
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        if "parent_review_status" not in columns:
            op.add_column(table_name, sa.Column("parent_review_status", sa.String(length=16), nullable=True, server_default="NOT_REQUIRED"))
        if index_name not in {index["name"] for index in inspector.get_indexes(table_name)}:
            op.create_index(index_name, table_name, ["parent_review_status"])
    tables = set(inspector.get_table_names())
    if "parent_accounts" not in tables:
        op.create_table(
        "parent_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("password_set_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "ix_parent_accounts_email" not in {index["name"] for index in sa.inspect(bind).get_indexes("parent_accounts")}:
        op.create_index("ix_parent_accounts_email", "parent_accounts", ["email"], unique=True)

    if "parent_access_grants" not in tables:
        op.create_table(
        "parent_access_grants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("parent_account_id", sa.Integer(), sa.ForeignKey("parent_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("child_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_email", sa.String(length=320), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        )
    grant_indexes = {index["name"] for index in sa.inspect(bind).get_indexes("parent_access_grants")}
    for index_name, columns, unique in (("ix_parent_access_grants_child_user_id", ["child_user_id"], False), ("ix_parent_access_grants_parent_account_id", ["parent_account_id"], False), ("ix_parent_access_grants_parent_email", ["parent_email"], False), ("ix_parent_access_grants_token_hash", ["token_hash"], True), ("ix_parent_access_grants_expires_at", ["expires_at"], False)):
        if index_name not in grant_indexes:
            op.create_index(index_name, "parent_access_grants", columns, unique=unique)

    if "parent_sessions" not in tables:
        op.create_table(
        "parent_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("grant_id", sa.Integer(), sa.ForeignKey("parent_access_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        )
    session_indexes = {index["name"] for index in sa.inspect(bind).get_indexes("parent_sessions")}
    for index_name, columns, unique in (("ix_parent_sessions_grant_id", ["grant_id"], False), ("ix_parent_sessions_token_hash", ["token_hash"], True), ("ix_parent_sessions_expires_at", ["expires_at"], False)):
        if index_name not in session_indexes:
            op.create_index(index_name, "parent_sessions", columns, unique=unique)


def downgrade() -> None:
    op.drop_index("ix_chat_requests_parent_review_status", table_name="chat_requests")
    op.drop_column("chat_requests", "parent_review_status")
    op.drop_index("ix_friend_requests_parent_review_status", table_name="friend_requests")
    op.drop_column("friend_requests", "parent_review_status")
    op.drop_index("ix_parent_sessions_expires_at", table_name="parent_sessions")
    op.drop_index("ix_parent_sessions_token_hash", table_name="parent_sessions")
    op.drop_index("ix_parent_sessions_grant_id", table_name="parent_sessions")
    op.drop_table("parent_sessions")
    op.drop_index("ix_parent_access_grants_expires_at", table_name="parent_access_grants")
    op.drop_index("ix_parent_access_grants_token_hash", table_name="parent_access_grants")
    op.drop_index("ix_parent_access_grants_parent_email", table_name="parent_access_grants")
    op.drop_index("ix_parent_access_grants_child_user_id", table_name="parent_access_grants")
    op.drop_table("parent_access_grants")
    op.drop_index("ix_parent_accounts_email", table_name="parent_accounts")
    op.drop_table("parent_accounts")
