"""Facts that cannot be worked out later, such as the names of that moment and what the owner confirmed.

Existing data is filled as far as it tells. What it does not tell stays the cautious answer: "chosen" for
an answer, "ever started" for a recording with a place in it. See docs/architecture/data-model.md.

Revision ID: 0003_facts_to_keep
Revises: b6_reader_warnings
"""

import re
import unicodedata

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_facts_to_keep"
down_revision = "b6_reader_warnings"
branch_labels = None
depends_on = None

# Every recording with a place in it, and all that were joined with one. Also a place at 2 seconds, although
# the column says 10: the owner may have watched for hours and then started again, and nothing here tells.
# Neither mistake is harmless. Counted as started, it hides a note, and where nothing was finished it lets a
# range reach up to that recording. Not counted, it would show a note too early.
MARK_STARTED = """
    WITH RECURSIVE started(id) AS (
        SELECT unnest(ARRAY[rendition.recording_id, rendition.home_recording_id])
        FROM rendition JOIN playback_position ON playback_position.content_id = rendition.content_id
        UNION
        SELECT recording.id FROM recording JOIN started ON recording.merged_into_id = started.id
    )
    UPDATE recording SET ever_started = true WHERE id IN (SELECT id FROM started)
"""

# The events are read once, not once per recording.
KEEP_DATE_ANSWERS = """
    UPDATE recording
    SET date_answer = 'chosen', date_answered_at = answered.at
    FROM recording AS dated
    LEFT JOIN (
        SELECT target_id, max(occurred_at) AS at
        FROM activity_event
        WHERE action = 'recording.date_set'
        GROUP BY target_id
    ) AS answered ON answered.target_id = dated.id::text
    WHERE dated.id = recording.id AND dated.recorded_origin = 'owner'
"""

# Only the text of the review says that the owner accepted the suggestion. It ends in one of two words.
FIND_CONFIRMED_GAMES = """
    UPDATE game_rule SET answer = 'confirmed'
    FROM (
        SELECT DISTINCT changed.name
        FROM activity_event
        CROSS JOIN LATERAL jsonb_object_keys(
            CASE WHEN jsonb_typeof(changes) = 'object' THEN changes END
        ) AS changed(name)
        WHERE action = 'recordings.reviewed' AND summary LIKE '%, confirmed.'
    ) AS reviewed
    WHERE scope = 'recording' AND reviewed.name = 'game_rule:' || game_rule.id || '.active'
"""

FILL_RULES = """
    UPDATE game_rule
    SET changed_at = created_at,
        no_game = CASE WHEN game_id IS NULL THEN 'not_a_game' END,
        match = CASE WHEN scope = 'pattern' AND pattern !~ '[*?]' THEN 'contains' END
"""

# An order that the owner saved stays as it is.
KEEP_ORDER = """
    UPDATE playthrough SET order_mode = 'by_hand'
    WHERE EXISTS (
        SELECT FROM recording
        WHERE playthrough_id = playthrough.id AND playthrough_origin = 'owner' AND position IS NOT NULL
    )
"""

FILL_SUGGESTIONS = """
    UPDATE playthrough
    SET suggestion = jsonb_build_object(
        'reason', 'folder_name', 'folder_entry_ids', jsonb_build_array(folder_entry_id)
    )
    WHERE folder_entry_id IS NOT NULL
"""

FIND_CLOSED_REASONS = """
    UPDATE playthrough SET closed_reason = closing.reason
    FROM (
        SELECT DISTINCT ON (target_id)
            target_id,
            CASE
                WHEN action LIKE '%.undone' THEN 'undone'
                WHEN action = 'playthroughs.organised' THEN 'ungrouped'
                ELSE 'other_game'
            END AS reason
        FROM activity_event
        WHERE target_type = 'playthrough' AND changes -> 'active' ->> 'after' = 'false'
        ORDER BY target_id, occurred_at DESC, id DESC
    ) AS closing
    WHERE closing.target_id = playthrough.id::text AND removed_at IS NOT NULL
"""

# Files that were there already are not new, so only answered ones get a row.
KEEP_REVIEWS = """
    INSERT INTO new_file (id, entry_id, content_id, became_new_at, answered_at)
    SELECT gen_random_uuid(), entry.id, entry.content_id, min(entry.first_seen_at), min(recording.reviewed_at)
    FROM recording
    JOIN rendition ON recording.id IN (rendition.recording_id, rendition.home_recording_id)
    JOIN entry ON entry.content_id = rendition.content_id
    WHERE recording.reviewed_at IS NOT NULL AND entry.kind = 'file'
    GROUP BY entry.id, entry.content_id
"""

FILL = (
    MARK_STARTED,
    KEEP_DATE_ANSWERS,
    FIND_CONFIRMED_GAMES,
    FILL_RULES,
    KEEP_ORDER,
    FILL_SUGGESTIONS,
    FIND_CLOSED_REASONS,
    KEEP_REVIEWS,
    "UPDATE copy_candidate SET answer_relation = relation WHERE state = 'accepted'",
    "UPDATE playback_position SET furthest_ms = position_ms",
    "UPDATE saved_search SET words = filters ->> 'q', filters = filters - 'q' WHERE filters ? 'q'",
    """
    UPDATE saved_search
    SET place = jsonb_build_object('kind', 'folder', 'id', scope -> 'folder_id')
    WHERE scope ->> 'folder_id' IS NOT NULL
    """,
    # A new account will start dark. One that never chose keeps following the device.
    """
    INSERT INTO app_setting (key, value, updated_at)
    SELECT 'preferences', '{"theme": "system"}'::jsonb, now() FROM owner
    ON CONFLICT (key) DO NOTHING
    """,
)


def _rewrite_source_keys() -> None:
    """Keys were made from the path of the folder. From now on they come from the name, for addresses."""
    connection = op.get_bind()
    sources = connection.execute(sa.text("SELECT id, display_name FROM source ORDER BY created_at, id")).all()
    # Out of the way first: a new key can equal the old key of another source.
    connection.execute(sa.text("UPDATE source SET key = 'old:' || id"))
    taken = {"files"}

    for number, (source_id, name) in enumerate(sources, start=1):
        plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        wanted = re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or f"source-{number}"
        key = wanted
        copy = 2

        while key in taken:
            key = f"{wanted}-{copy}"
            copy += 1

        taken.add(key)
        connection.execute(
            sa.text("UPDATE source SET key = :key WHERE id = :id"), {"key": key, "id": source_id}
        )


def upgrade() -> None:
    _rewrite_source_keys()

    op.create_table(
        "former_path",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_former_path_entry_id_entry")),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], name=op.f("fk_former_path_source_id_source")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_former_path")),
    )

    op.create_table(
        "new_file",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("became_new_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("put_off_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_new_file_content_id_content")),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_new_file_entry_id_entry")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_new_file")),
        sa.UniqueConstraint("entry_id", "content_id", name=op.f("uq_new_file_entry_id_content_id")),
    )

    op.create_table(
        "version_answer",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("answer IN ('left', 'carried_over')", name=op.f("ck_version_answer_answer")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_version_answer_content_id_content")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_version_answer_entry_id_entry")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_version_answer")),
        sa.UniqueConstraint("entry_id", "content_id", name=op.f("uq_version_answer_entry_id_content_id")),
    )

    op.create_table(
        "playthrough_tie",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("playthrough_id", sa.Uuid(), nullable=False),
        sa.Column("first_recording_id", sa.Uuid(), nullable=False),
        sa.Column("second_recording_id", sa.Uuid(), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "first_recording_id <> second_recording_id", name=op.f("ck_playthrough_tie_two_recordings")
        ),
        sa.ForeignKeyConstraint(
            ["first_recording_id"],
            ["recording.id"],
            name=op.f("fk_playthrough_tie_first_recording_id_recording"),
        ),
        sa.ForeignKeyConstraint(
            ["playthrough_id"], ["playthrough.id"], name=op.f("fk_playthrough_tie_playthrough_id_playthrough")
        ),
        sa.ForeignKeyConstraint(
            ["second_recording_id"],
            ["recording.id"],
            name=op.f("fk_playthrough_tie_second_recording_id_recording"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_playthrough_tie")),
    )

    op.create_index(op.f("ix_former_path_entry_id"), "former_path", ["entry_id"])
    op.create_index(
        op.f("ix_former_path_source_id_relative_path_until"),
        "former_path",
        ["source_id", "relative_path", "until"],
    )

    op.create_index(op.f("ix_new_file_became_new_at"), "new_file", ["became_new_at"])
    op.create_index(op.f("ix_new_file_content_id"), "new_file", ["content_id"])

    op.create_index(op.f("ix_version_answer_content_id"), "version_answer", ["content_id"])

    op.create_index(op.f("ix_playthrough_tie_first_recording_id"), "playthrough_tie", ["first_recording_id"])
    op.create_index(op.f("ix_playthrough_tie_playthrough_id"), "playthrough_tie", ["playthrough_id"])
    op.create_index(
        op.f("ix_playthrough_tie_second_recording_id"), "playthrough_tie", ["second_recording_id"]
    )
    op.create_index(
        "uq_playthrough_tie_pair",
        "playthrough_tie",
        [
            "playthrough_id",
            sa.literal_column("least(first_recording_id, second_recording_id)"),
            sa.literal_column("greatest(first_recording_id, second_recording_id)"),
        ],
        unique=True,
    )

    op.add_column(
        "activity_event",
        sa.Column("context", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "activity_event",
        sa.Column("facts", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "activity_event",
        sa.Column("marks", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column("activity_event", sa.Column("device_label", sa.Text(), nullable=True))
    op.add_column("activity_event", sa.Column("auth_session_id", sa.Uuid(), nullable=True))
    op.add_column("activity_event", sa.Column("answers_event_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_activity_event_answers_event_id"), "activity_event", ["answers_event_id"])
    op.create_index(
        "ix_activity_event_context",
        "activity_event",
        ["context"],
        postgresql_using="gin",
        postgresql_ops={"context": "jsonb_path_ops"},
    )
    op.create_foreign_key(
        op.f("fk_activity_event_answers_event_id_activity_event"),
        "activity_event",
        "activity_event",
        ["answers_event_id"],
        ["id"],
    )

    op.add_column("bookmark", sa.Column("funny", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("bookmark", sa.Column("copied_from_id", sa.Uuid(), nullable=True))
    op.add_column("bookmark", sa.Column("left_behind_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_index(
        op.f("uq_bookmark_live_entry"),
        table_name="bookmark",
        postgresql_where="((deleted_at IS NULL) AND (page_number IS NULL))",
    )
    op.create_index(
        "uq_bookmark_live_entry",
        "bookmark",
        ["entry_id", "content_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL AND entry_id IS NOT NULL AND page_number IS NULL"),
    )
    op.create_index(op.f("ix_bookmark_copied_from_id"), "bookmark", ["copied_from_id"])
    op.create_foreign_key(
        op.f("fk_bookmark_copied_from_id_bookmark"), "bookmark", "bookmark", ["copied_from_id"], ["id"]
    )

    op.add_column("content", sa.Column("found_kind", sa.Text(), nullable=True))

    op.add_column("copy_candidate", sa.Column("answer_relation", sa.Text(), nullable=True))

    op.add_column("entry", sa.Column("first_seen_event_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_entry_first_seen_event_id"), "entry", ["first_seen_event_id"])
    op.create_foreign_key(
        op.f("fk_entry_first_seen_event_id_activity_event"),
        "entry",
        "activity_event",
        ["first_seen_event_id"],
        ["id"],
    )

    op.add_column("game", sa.Column("playthroughs_version", sa.Integer(), nullable=False, server_default="1"))

    op.add_column("game_rule", sa.Column("no_game", sa.Text(), nullable=True))
    op.add_column("game_rule", sa.Column("answer", sa.Text(), nullable=False, server_default="chosen"))
    op.add_column("game_rule", sa.Column("match", sa.Text(), nullable=True))
    op.add_column(
        "game_rule",
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("game_rule", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))

    op.add_column("moment", sa.Column("funny", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("moment", sa.Column("copied_from_id", sa.Uuid(), nullable=True))
    op.add_column("moment", sa.Column("left_behind_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_moment_copied_from_id"), "moment", ["copied_from_id"])
    op.create_foreign_key(
        op.f("fk_moment_copied_from_id_moment"), "moment", "moment", ["copied_from_id"], ["id"]
    )

    op.add_column("note", sa.Column("playthrough_id", sa.Uuid(), nullable=True))
    op.add_column(
        "note",
        sa.Column("came_from", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column("note", sa.Column("copied_from_id", sa.Uuid(), nullable=True))
    op.add_column("note", sa.Column("left_behind_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("note", sa.Column("body_before", sa.Text(), nullable=True))
    op.add_column("note", sa.Column("edit_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("note", sa.Column("edit_device_label", sa.Text(), nullable=True))
    op.add_column("note", sa.Column("edit_auth_session_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_note_copied_from_id"), "note", ["copied_from_id"])
    op.create_index(op.f("ix_note_playthrough_id"), "note", ["playthrough_id"])
    op.create_foreign_key(op.f("fk_note_copied_from_id_note"), "note", "note", ["copied_from_id"], ["id"])
    op.create_foreign_key(
        op.f("fk_note_playthrough_id_playthrough"), "note", "playthrough", ["playthrough_id"], ["id"]
    )

    op.add_column("playback_position", sa.Column("furthest_ms", sa.BigInteger(), nullable=True))

    op.add_column(
        "playthrough",
        sa.Column("suggestion", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column("playthrough", sa.Column("order_mode", sa.Text(), nullable=False, server_default="by_time"))
    op.add_column("playthrough", sa.Column("refused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("playthrough", sa.Column("closed_reason", sa.Text(), nullable=True))
    op.add_column("playthrough", sa.Column("forwards_to_id", sa.Uuid(), nullable=True))
    op.add_column("playthrough", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.create_index(op.f("ix_playthrough_forwards_to_id"), "playthrough", ["forwards_to_id"])
    op.create_foreign_key(
        op.f("fk_playthrough_forwards_to_id_playthrough"),
        "playthrough",
        "playthrough",
        ["forwards_to_id"],
        ["id"],
    )

    op.add_column("recording", sa.Column("suggested_playthrough_id", sa.Uuid(), nullable=True))
    op.add_column("recording", sa.Column("suggested_reason", sa.Text(), nullable=True))
    op.add_column("recording", sa.Column("suggestion_refused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "recording", sa.Column("place_by_owner", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column("recording", sa.Column("date_answer", sa.Text(), nullable=True))
    op.add_column("recording", sa.Column("date_answered_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "recording", sa.Column("ever_started", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_index(op.f("ix_recording_suggested_playthrough_id"), "recording", ["suggested_playthrough_id"])
    op.create_foreign_key(
        op.f("fk_recording_suggested_playthrough_id_playthrough"),
        "recording",
        "playthrough",
        ["suggested_playthrough_id"],
        ["id"],
    )

    op.add_column("saved_search", sa.Column("words", sa.Text(), nullable=True))
    op.add_column(
        "saved_search",
        sa.Column("place", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.add_column("saved_search", sa.Column("kind", sa.Text(), nullable=True))

    op.create_unique_constraint(op.f("uq_source_root_path"), "source", ["root_path"])

    op.create_check_constraint(
        op.f("ck_recording_date_answer"), "recording", "date_answer IN ('confirmed', 'chosen')"
    )
    op.create_check_constraint(op.f("ck_game_rule_answer"), "game_rule", "answer IN ('confirmed', 'chosen')")
    op.create_check_constraint(
        op.f("ck_game_rule_match"), "game_rule", "match IN ('starts_with', 'contains')"
    )
    op.create_check_constraint(
        op.f("ck_game_rule_no_game"), "game_rule", "no_game IN ('not_a_game', 'not_known')"
    )
    op.create_check_constraint(
        op.f("ck_playthrough_order_mode"), "playthrough", "order_mode IN ('by_time', 'by_hand')"
    )
    op.create_check_constraint(
        op.f("ck_playthrough_closed_reason"),
        "playthrough",
        "closed_reason IN ('ungrouped', 'joined', 'moved', 'taken_out', 'other_game', 'refused', 'undone')",
    )
    op.create_check_constraint(
        op.f("ck_copy_candidate_answer_relation"),
        "copy_candidate",
        "answer_relation IN ('same_timeline', 'excerpt', 'part')",
    )
    op.create_check_constraint(
        op.f("ck_content_found_kind"),
        "content",
        "found_kind IN ('video', 'image', 'pdf', 'svg', 'html', 'other')",
    )
    op.drop_constraint(op.f("ck_note_has_target"), "note", type_="check")
    op.create_check_constraint(
        op.f("ck_note_has_target"),
        "note",
        "num_nonnulls(content_id, entry_id, recording_id, playthrough_id) >= 1",
    )

    for statement in FILL:
        op.execute(statement)

    for table, column in (
        ("bookmark", "funny"),
        ("game", "playthroughs_version"),
        ("game_rule", "answer"),
        ("game_rule", "changed_at"),
        ("game_rule", "version"),
        ("moment", "funny"),
        ("playthrough", "order_mode"),
        ("playthrough", "version"),
        ("recording", "place_by_owner"),
        ("recording", "ever_started"),
    ):
        op.alter_column(table, column, server_default=None)


def downgrade() -> None:
    raise NotImplementedError("This would lose the owner's decisions. Restore a backup instead.")
