"""Allow messages to reference privately shared files."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_message_attachments"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("messages")}
    if "attachment_file_id" not in columns:
        op.add_column("messages", sa.Column("attachment_file_id", sa.Integer(), nullable=True))
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("messages")}
    if "ix_messages_attachment_file_id" not in indexes:
        op.create_index("ix_messages_attachment_file_id", "messages", ["attachment_file_id"])


def downgrade() -> None:
    op.drop_constraint("fk_messages_attachment_file_id_files", "messages", type_="foreignkey")
    op.drop_index("ix_messages_attachment_file_id", table_name="messages")
    op.drop_column("messages", "attachment_file_id")
