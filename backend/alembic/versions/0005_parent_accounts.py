"""Add separate parent accounts for password-based supervision login."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_parent_accounts"
down_revision: Union[str, None] = "0004_parent_supervision"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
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
        op.create_index("ix_parent_accounts_email", "parent_accounts", ["email"], unique=True)
    grant_columns = {column["name"] for column in sa.inspect(bind).get_columns("parent_access_grants")}
    if "parent_account_id" not in grant_columns:
        op.add_column("parent_access_grants", sa.Column("parent_account_id", sa.Integer(), sa.ForeignKey("parent_accounts.id", ondelete="SET NULL"), nullable=True))
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("parent_access_grants")}
    if "ix_parent_access_grants_parent_account_id" not in indexes:
        op.create_index("ix_parent_access_grants_parent_account_id", "parent_access_grants", ["parent_account_id"])


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("parent_access_grants")}
    if "ix_parent_access_grants_parent_account_id" in indexes:
        op.drop_index("ix_parent_access_grants_parent_account_id", table_name="parent_access_grants")
    grant_columns = {column["name"] for column in sa.inspect(bind).get_columns("parent_access_grants")}
    if "parent_account_id" in grant_columns:
        op.drop_column("parent_access_grants", "parent_account_id")
