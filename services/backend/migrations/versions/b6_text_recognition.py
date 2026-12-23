"""Text recognition per page or image, two texts per page, and why a file could not be read.

Revision ID: b6_text_recognition
Revises: 0002_jobs
"""

import sqlalchemy as sa
from alembic import op

revision = "b6_text_recognition"
down_revision = "0002_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "text_recognition",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("languages", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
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
    op.create_table(
        "document_reading",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('image', 'pdf')", name=op.f("ck_document_reading_kind")),
        sa.CheckConstraint("state IN ('running', 'failed')", name=op.f("ck_document_reading_state")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_document_reading_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", "kind", name=op.f("pk_document_reading")),
    )
    op.add_column("document_info", sa.Column("recognition_read_to", sa.Integer(), nullable=True))

    # Embedded and recognised text of one page live side by side.
    op.drop_constraint(op.f("uq_document_page_content_id_page_number"), "document_page", type_="unique")
    op.create_unique_constraint(
        op.f("uq_document_page_content_id_page_number_text_source"),
        "document_page",
        ["content_id", "page_number", "text_source"],
    )


def downgrade() -> None:
    # The old rule has room for one text per page. Recognised text can be made again.
    op.execute(
        """
        DELETE FROM document_page AS recognised
        USING document_page AS embedded
        WHERE recognised.text_source = 'ocr'
          AND embedded.text_source = 'embedded'
          AND embedded.content_id = recognised.content_id
          AND embedded.page_number = recognised.page_number
        """
    )
    op.drop_constraint(
        op.f("uq_document_page_content_id_page_number_text_source"), "document_page", type_="unique"
    )
    op.create_unique_constraint(
        op.f("uq_document_page_content_id_page_number"), "document_page", ["content_id", "page_number"]
    )
    op.drop_column("document_info", "recognition_read_to")
    op.drop_table("document_reading")
    op.drop_table("text_recognition")
