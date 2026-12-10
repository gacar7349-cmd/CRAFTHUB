"""Add age groups and parental consent state to accounts and registrations."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_youth_protection"
down_revision: Union[str, None] = "0002_message_attachments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    for name, column in {
        "birth_date": sa.Column("birth_date", sa.Date(), nullable=True),
        "age_group": sa.Column("age_group", sa.String(length=16), nullable=True, server_default="ADULT_18_PLUS"),
        "parental_consent_verified": sa.Column("parental_consent_verified", sa.Boolean(), nullable=True, server_default=sa.false()),
    }.items():
        if name not in user_columns:
            op.add_column("users", column)
    if "ix_users_age_group" not in {index["name"] for index in inspector.get_indexes("users")}:
        op.create_index("ix_users_age_group", "users", ["age_group"])

    registration_columns = {column["name"] for column in inspector.get_columns("registration_requests")}
    registration_fields = {
        "birth_date": sa.Column("birth_date", sa.Date(), nullable=True),
        "age_group": sa.Column("age_group", sa.String(length=16), nullable=True, server_default="ADULT_18_PLUS"),
        "parent_email": sa.Column("parent_email", sa.String(length=320), nullable=True),
        "parental_consent_token_hash": sa.Column("parental_consent_token_hash", sa.String(length=128), nullable=True),
        "parental_consent_verified": sa.Column("parental_consent_verified", sa.Boolean(), nullable=True, server_default=sa.false()),
        "parental_consent_at": sa.Column("parental_consent_at", sa.DateTime(timezone=True), nullable=True),
        "accepted_terms_at": sa.Column("accepted_terms_at", sa.DateTime(timezone=True), nullable=True),
        "accepted_privacy_at": sa.Column("accepted_privacy_at", sa.DateTime(timezone=True), nullable=True),
        "accepted_youth_safety_at": sa.Column("accepted_youth_safety_at", sa.DateTime(timezone=True), nullable=True),
    }
    for name, column in registration_fields.items():
        if name not in registration_columns:
            op.add_column("registration_requests", column)
    registration_indexes = {index["name"] for index in inspector.get_indexes("registration_requests")}
    if "ix_registration_requests_age_group" not in registration_indexes:
        op.create_index("ix_registration_requests_age_group", "registration_requests", ["age_group"])
    if "ix_registration_requests_parental_consent_token_hash" not in registration_indexes:
        op.create_index("ix_registration_requests_parental_consent_token_hash", "registration_requests", ["parental_consent_token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_registration_requests_parental_consent_token_hash", table_name="registration_requests")
    op.drop_index("ix_registration_requests_age_group", table_name="registration_requests")
    op.drop_column("registration_requests", "accepted_youth_safety_at")
    op.drop_column("registration_requests", "accepted_privacy_at")
    op.drop_column("registration_requests", "accepted_terms_at")
    op.drop_column("registration_requests", "parental_consent_at")
    op.drop_column("registration_requests", "parental_consent_verified")
    op.drop_column("registration_requests", "parental_consent_token_hash")
    op.drop_column("registration_requests", "parent_email")
    op.drop_column("registration_requests", "age_group")
    op.drop_column("registration_requests", "birth_date")
    op.drop_index("ix_users_age_group", table_name="users")
    op.drop_column("users", "parental_consent_verified")
    op.drop_column("users", "age_group")
    op.drop_column("users", "birth_date")
