"""Separate budgets of wrong tries per purpose, and browsers in which the owner signed in before.

Revision ID: 0002_auth_known_devices
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_auth_known_devices"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "known_device",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("last_signed_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_known_device")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_known_device_token_hash")),
    )

    # Tries made before the upgrade count as sign-ins. They are forgotten after minutes anyway.
    op.add_column("login_attempt", sa.Column("purpose", sa.Text(), nullable=False, server_default="sign_in"))
    op.alter_column("login_attempt", "purpose", server_default=None)
    op.create_check_constraint(
        op.f("ck_login_attempt_purpose"),
        "login_attempt",
        "purpose IN ('setup', 'sign_in', 'known_device', 'password_change', 'password_reset')",
    )


def downgrade() -> None:
    op.drop_column("login_attempt", "purpose")
    op.drop_table("known_device")
