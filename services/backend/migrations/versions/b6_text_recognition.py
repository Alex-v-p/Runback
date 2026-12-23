"""Progress of text recognition per page or image.

Revision ID: b6_text_recognition
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "b6_text_recognition"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "text_recognition",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("languages", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('pending', 'found', 'nothing', 'failed')",
            name=op.f("ck_text_recognition_state"),
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_text_recognition_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", "page_number", name=op.f("pk_text_recognition")),
    )


def downgrade() -> None:
    op.drop_table("text_recognition")
