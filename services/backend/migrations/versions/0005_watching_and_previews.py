"""What stays known about watching, two previews side by side, and bookmarks that were left behind.

Revision ID: 0005_watching_and_previews
Revises: 0004_design_records
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_watching_and_previews"
down_revision = "0004_design_records"
branch_labels = None
depends_on = None

# Undo of an owner's date left the answer behind: it has no meaning without a date of the owner.
CLEAR_LEFT_DATE_ANSWERS = """
    UPDATE recording SET date_answer = NULL, date_answered_at = NULL
    WHERE recorded_origin IS DISTINCT FROM 'owner'
      AND (date_answer IS NOT NULL OR date_answered_at IS NOT NULL)
"""

# Since 0003 nothing wrote these two. A place of less than 10 seconds is only a look at the start. Those that
# 0003 counted as started stay so: it can be a recording that was watched and then started again.
KEEP_FURTHEST = "UPDATE playback_position SET furthest_ms = greatest(furthest_ms, position_ms)"

MARK_STARTED_SINCE = """
    WITH RECURSIVE started(id) AS (
        SELECT unnest(ARRAY[rendition.recording_id, rendition.home_recording_id])
        FROM rendition JOIN playback_position ON playback_position.content_id = rendition.content_id
        WHERE playback_position.position_ms >= 10000 OR playback_position.finished
        UNION
        SELECT recording.id FROM recording JOIN started ON recording.merged_into_id = started.id
    )
    UPDATE recording SET ever_started = true
    WHERE NOT ever_started AND id IN (SELECT id FROM started)
"""

# An excerpt that ended is not the whole recording. It is that of the recording made for the excerpt itself,
# which shows again when the two are taken apart.
MARK_FINISHED = """
    UPDATE recording SET ever_finished = true
    WHERE id IN (
        SELECT CASE WHEN rendition.role = 'original' THEN rendition.recording_id
                    ELSE rendition.home_recording_id END
        FROM rendition JOIN playback_position ON playback_position.content_id = rendition.content_id
        WHERE playback_position.finished
    )
"""

# Only previews remember their job. For all others the day is not known.
KEEP_DAY_OF_PREVIEWS = """
    UPDATE derived_asset SET made_at = job.finished_at
    FROM job
    WHERE job.id::text = derived_asset.detail ->> 'job_id'
      AND job.state = 'succeeded'
      AND derived_asset.state = 'ready'
"""

FILL = (
    CLEAR_LEFT_DATE_ANSWERS,
    KEEP_FURTHEST,
    MARK_STARTED_SINCE,
    MARK_FINISHED,
    KEEP_DAY_OF_PREVIEWS,
)


def upgrade() -> None:
    op.add_column(
        "recording", sa.Column("ever_finished", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    # Old data stays 0: how long something was played was never kept.
    op.add_column("rendition", sa.Column("played_ms", sa.BigInteger(), nullable=False, server_default="0"))

    op.add_column("derived_asset", sa.Column("number", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(
        "derived_asset", sa.Column("is_chosen", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.add_column("derived_asset", sa.Column("made_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("uq_derived_asset_content_id_kind_config_key"), "derived_asset", type_="unique")
    op.create_unique_constraint(
        op.f("uq_derived_asset_content_id_kind_config_key_number"),
        "derived_asset",
        ["content_id", "kind", "config_key", "number"],
    )
    op.create_index(
        "uq_derived_asset_chosen",
        "derived_asset",
        ["content_id", "kind", "config_key"],
        unique=True,
        postgresql_where=sa.text("is_chosen"),
    )

    # A bookmark that was left behind in an earlier version does not count any more.
    op.drop_index("uq_bookmark_live_entry", table_name="bookmark")
    op.create_index(
        "uq_bookmark_live_entry",
        "bookmark",
        ["entry_id", "content_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND left_behind_at IS NULL AND entry_id IS NOT NULL AND page_number IS NULL"
        ),
    )
    op.drop_index("uq_bookmark_live_page", table_name="bookmark")
    op.create_index(
        "uq_bookmark_live_page",
        "bookmark",
        ["entry_id", "content_id", "page_number"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND left_behind_at IS NULL AND page_number IS NOT NULL"),
    )

    for statement in FILL:
        op.execute(statement)

    for table, column in (
        ("recording", "ever_finished"),
        ("rendition", "played_ms"),
        ("derived_asset", "number"),
        ("derived_asset", "is_chosen"),
    ):
        op.alter_column(table, column, server_default=None)


def downgrade() -> None:
    raise NotImplementedError("This would lose what is known about watching. Restore a backup instead.")
