"""What a check found and when it began, the number of this installation, and its last restore.

Revision ID: 0007_checks_and_restores
Revises: 0006_activity_search
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_checks_and_restores"
down_revision = "0006_activity_search"
branch_labels = None
depends_on = None

# A check saves the end of its run and that of the year at the same moment, so an equal time is that run.
KEEP_START_OF_CHECKS = """
    UPDATE dataset SET last_complete_scan_started_at = run.started_at
    FROM (
        SELECT dataset_id, finished_at, min(started_at) AS started_at
        FROM scan_run WHERE state = 'complete'
        GROUP BY dataset_id, finished_at
    ) AS run
    WHERE run.dataset_id = dataset.id AND run.finished_at = dataset.last_complete_scan_at
"""

# Only a complete check makes a file missing. A record that was joined into another one is not a lost file.
KEEP_GONE = """
    UPDATE entry_content SET last_found = 'gone'
    FROM entry
    WHERE entry.id = entry_content.entry_id
      AND entry.kind = 'file' AND entry.presence = 'missing' AND entry.joined_into_id IS NULL
      AND entry.content_id = entry_content.content_id AND entry_content.valid_to IS NULL
"""

# Other bytes were read under its name, and these did not come back since. A closed interval alone does not
# say that: it also ends when a file is being written over or can't be read.
KEEP_OTHER_FILE = """
    UPDATE entry_content SET last_found = 'other_file'
    FROM entry
    WHERE entry.id = entry_content.entry_id AND entry.joined_into_id IS NULL
      AND entry_content.valid_to IS NOT NULL
      AND EXISTS (
          SELECT FROM entry_content AS later
          WHERE later.entry_id = entry_content.entry_id AND later.reason = 'replaced'
            AND later.content_id <> entry_content.content_id
            AND later.valid_from >= entry_content.valid_to
      )
      AND NOT EXISTS (
          SELECT FROM entry_content AS returned
          WHERE returned.entry_id = entry_content.entry_id
            AND returned.content_id = entry_content.content_id
            AND returned.valid_from > entry_content.valid_from
      )
"""

# The first one that was made of each picture. The others stay as they are.
KEEP_PICTURE_HOLDERS = """
    UPDATE saved_frame SET holds_picture = true
    WHERE id IN (
        SELECT DISTINCT ON (content_id, frame_ms, kept) id
        FROM saved_frame
        WHERE state = 'ready' AND frame_ms IS NOT NULL AND deleted_at IS NULL
        ORDER BY content_id, frame_ms, kept, created_at, id
    )
"""

FILL = (KEEP_START_OF_CHECKS, KEEP_GONE, KEEP_OTHER_FILE, KEEP_PICTURE_HOLDERS)


def upgrade() -> None:
    op.create_table(
        "installation",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("number", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restores", sa.Integer(), nullable=False),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restored_backup_id", sa.Uuid(), nullable=True),
        sa.Column("restored_backup_made_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_installation_single_installation")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_installation")),
    )
    op.create_table(
        "damage_check",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restores", sa.Integer(), nullable=False),
        sa.Column("found_damage", sa.Boolean(), nullable=False),
        sa.CheckConstraint("kind IN ('ends', 'whole')", name=op.f("ck_damage_check_kind")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_damage_check_content_id_content")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_damage_check_entry_id_entry")),
        sa.PrimaryKeyConstraint("entry_id", "content_id", "kind", name=op.f("pk_damage_check")),
    )
    op.create_index(op.f("ix_damage_check_content_id"), "damage_check", ["content_id"])

    op.add_column(
        "dataset", sa.Column("last_complete_scan_started_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "dataset", sa.Column("last_complete_scan_restores", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("entry_content", sa.Column("last_found", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_entry_content_last_found"),
        "entry_content",
        "last_found IN ('there', 'gone', 'other_file', 'away', 'not_allowed')",
    )
    op.create_index(
        "ix_entry_marked_folder",
        "entry",
        ["source_id", "relative_path"],
        postgresql_where=sa.text("kind = 'directory' AND (left_out_at IS NOT NULL OR access <> 'ok')"),
    )

    op.add_column("job", sa.Column("dataset_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_job_dataset_id_dataset"), "job", "dataset", ["dataset_id"], ["id"])
    op.create_index(op.f("ix_job_dataset_id_state"), "job", ["dataset_id", "state"])

    op.add_column("copy_candidate", sa.Column("piece_starts_at_ms", sa.BigInteger(), nullable=True))
    op.add_column("image_info", sa.Column("page_count", sa.Integer(), nullable=True))

    for table in ("derived_asset", "saved_frame", "moment_picture"):
        op.add_column(table, sa.Column("made_from", postgresql.JSONB(none_as_null=True), nullable=True))

    op.drop_constraint(op.f("ck_derived_asset_kind"), "derived_asset", type_="check")
    op.create_check_constraint(
        op.f("ck_derived_asset_kind"),
        "derived_asset",
        "kind IN ('thumbnail', 'seek_sheet', 'preview', 'page_image', 'sound_track', 'subtitles')",
    )
    op.drop_constraint(op.f("ck_media_probe_duration_source"), "media_probe", type_="check")
    op.create_check_constraint(
        op.f("ck_media_probe_duration_source"),
        "media_probe",
        "duration_source IN ('video_stream', 'container', 'measured')",
    )

    op.add_column(
        "saved_frame", sa.Column("holds_picture", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_index(
        "uq_saved_frame_picture",
        "saved_frame",
        ["content_id", "frame_ms", "kept"],
        unique=True,
        postgresql_where=sa.text("holds_picture AND deleted_at IS NULL"),
    )

    for statement in FILL:
        op.execute(statement)

    op.alter_column("dataset", "last_complete_scan_restores", server_default=None)
    op.alter_column("saved_frame", "holds_picture", server_default=None)


def downgrade() -> None:
    raise NotImplementedError("This would lose what the checks found. Restore a backup instead.")
