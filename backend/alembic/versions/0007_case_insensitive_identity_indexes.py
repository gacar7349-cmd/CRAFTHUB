"""Prevent case-variant duplicate account identities."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_case_insensitive_identity_indexes"
down_revision: Union[str, None] = "0006_project_parent_review"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _assert_no_duplicates(table: str, column: str) -> None:
    connection = op.get_bind()
    duplicates = connection.execute(
        sa.text(
            f"SELECT lower({column}) AS lookup_key, COUNT(*) AS amount "
            f"FROM {table} GROUP BY lower({column}) HAVING COUNT(*) > 1"
        )
    ).all()
    if duplicates:
        raise RuntimeError(
            f"Migration abgebrochen: {table}.{column} enthält case-insensitive Duplikate. "
            "Diese Konten müssen vor der Migration manuell geprüft werden."
        )


def upgrade() -> None:
    _assert_no_duplicates("users", "email")
    _assert_no_duplicates("parent_accounts", "email")
    indexes = {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("users")}
    if "uq_users_email_lookup" not in indexes:
        op.create_index("uq_users_email_lookup", "users", [sa.text("lower(email)")], unique=True)
    indexes = {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("parent_accounts")}
    if "uq_parent_accounts_email_lookup" not in indexes:
        op.create_index("uq_parent_accounts_email_lookup", "parent_accounts", [sa.text("lower(email)")], unique=True)


def downgrade() -> None:
    indexes = {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("parent_accounts")}
    if "uq_parent_accounts_email_lookup" in indexes:
        op.drop_index("uq_parent_accounts_email_lookup", table_name="parent_accounts")
    indexes = {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("users")}
    if "uq_users_email_lookup" in indexes:
        op.drop_index("uq_users_email_lookup", table_name="users")
