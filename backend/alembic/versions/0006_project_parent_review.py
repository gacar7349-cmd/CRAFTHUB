"""Require parent review for protected project invitations."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_project_parent_review"
down_revision: Union[str, None] = "0005_parent_accounts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("project_invitations")}
    if "parent_review_status" not in columns:
        op.add_column("project_invitations", sa.Column("parent_review_status", sa.String(length=16), nullable=True, server_default="NOT_REQUIRED"))
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("project_invitations")}
    if "ix_project_invitations_parent_review_status" not in indexes:
        op.create_index("ix_project_invitations_parent_review_status", "project_invitations", ["parent_review_status"])


def downgrade() -> None:
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("project_invitations")}
    if "ix_project_invitations_parent_review_status" in indexes:
        op.drop_index("ix_project_invitations_parent_review_status", table_name="project_invitations")
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("project_invitations")}
    if "parent_review_status" in columns:
        op.drop_column("project_invitations", "parent_review_status")
