"""Chapters, the source of a duration, full checks and saved frames.

Revision ID: 0002_media_details
Revises: 0002_games_decisions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_media_details"
down_revision = "0002_games_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_probe", sa.Column("duration_source", sa.Text(), nullable=True))
    op.add_column("media_probe", sa.Column("chapters", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("media_probe", sa.Column("full_check_job_id", sa.Uuid(), nullable=True))
    op.add_column("media_probe", sa.Column("full_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_media_probe_duration_source"),
        "media_probe",
        "duration_source IN ('video_stream', 'container')",
    )

    op.create_table(
        "saved_frame",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("at_ms", sa.BigInteger(), nullable=False),
        sa.Column("frame_ms", sa.BigInteger(), nullable=True),
        sa.Column("kept", sa.Boolean(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_event_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("state IN ('pending', 'ready', 'failed')", name=op.f("ck_saved_frame_state")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_saved_frame_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_frame")),
    )
    op.create_index(op.f("ix_saved_frame_content_id"), "saved_frame", ["content_id"])
    op.create_index(
        "uq_saved_frame_position",
        "saved_frame",
        ["content_id", "at_ms", "kept"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("saved_frame")
    op.drop_column("media_probe", "full_checked_at")
    op.drop_column("media_probe", "full_check_job_id")
    op.drop_column("media_probe", "chapters")
    op.drop_column("media_probe", "duration_source")
