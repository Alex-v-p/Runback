"""The other records that the screens of the first milestone need.

Revision ID: 0004_design_records
Revises: 0003_facts_to_keep
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_design_records"
down_revision = "0003_facts_to_keep"
branch_labels = None
depends_on = None

# The key of a refusal names a game, or only a hash of a title that had no game. Those stay where they are.
KEEP_REFUSED_GAMES = """
    INSERT INTO refused_game (id, recording_id, game_id, title, title_key, refused_at)
    SELECT
        gen_random_uuid(), recording.id, game.id, game.title, game.title_key,
        dismissed_suggestion.dismissed_at
    FROM dismissed_suggestion
    JOIN recording ON recording.id::text = split_part(key, ':', 2)
    JOIN game ON game.id::text = split_part(key, ':', 3)
    WHERE key LIKE 'not_game:%'
    ON CONFLICT DO NOTHING
"""

KEEP_OFF_THE_LIST = """
    UPDATE recording SET taken_off_list_at = dismissed.at
    FROM (
        SELECT rendition.recording_id, max(playback_position.dismissed_at) AS at
        FROM rendition JOIN playback_position ON playback_position.content_id = rendition.content_id
        GROUP BY rendition.recording_id
        HAVING bool_and(playback_position.dismissed_at IS NOT NULL)
    ) AS dismissed
    WHERE dismissed.recording_id = recording.id
"""

KEEP_TITLE_DATES = """
    UPDATE game SET title_set_at = coalesce(renamed.at, game.created_at)
    FROM game AS titled
    LEFT JOIN (
        SELECT target_id, max(occurred_at) AS at
        FROM activity_event
        WHERE action = 'game.renamed'
        GROUP BY target_id
    ) AS renamed ON renamed.target_id = titled.id::text
    WHERE titled.id = game.id AND titled.origin = 'owner'
"""

FILL = (
    KEEP_REFUSED_GAMES,
    KEEP_OFF_THE_LIST,
    KEEP_TITLE_DATES,
    """
    UPDATE game_alias SET kind = 'recognised'
    WHERE origin = 'suggested' AND evidence ->> 'kind' = 'same_name'
    """,
)


def upgrade() -> None:
    op.create_table(
        "backup_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('running', 'succeeded', 'failed')", name=op.f("ck_backup_run_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backup_run")),
    )

    op.create_table(
        "question",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("subject_key", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("detail", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("put_off_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('open', 'later', 'answered', 'gone')", name=op.f("ck_question_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_question")),
    )

    op.create_table(
        "request_result",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("route", sa.Text(), nullable=False),
        sa.Column("body_hash", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("answer", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('running', 'done')", name=op.f("ck_request_result_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_request_result")),
    )

    op.create_table(
        "scan_check",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("continues_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "state IN ('running', 'complete', 'stopped', 'failed')", name=op.f("ck_scan_check_state")
        ),
        sa.ForeignKeyConstraint(
            ["continues_id"], ["scan_check.id"], name=op.f("fk_scan_check_continues_id_scan_check")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scan_check")),
    )

    op.create_table(
        "search_text",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("words", sa.Text(), nullable=False),
        sa.Column("numbers", sa.Text(), nullable=False),
        sa.Column("ending", sa.Text(), nullable=True),
        sa.Column("surroundings", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_text")),
        sa.UniqueConstraint("target_type", "target_id", name=op.f("uq_search_text_target_type_target_id")),
    )

    op.create_table(
        "document_page_info",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("width_points", sa.REAL(), nullable=True),
        sa.Column("height_points", sa.REAL(), nullable=True),
        sa.Column("picture_state", sa.Text(), nullable=False),
        sa.Column("picture_error_code", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "picture_state IN ('pending', 'ready', 'failed')",
            name=op.f("ck_document_page_info_picture_state"),
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_document_page_info_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", "page_number", name=op.f("pk_document_page_info")),
    )

    op.create_table(
        "moment_picture",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("at_ms", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('pending', 'ready', 'failed')", name=op.f("ck_moment_picture_state")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_moment_picture_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_moment_picture")),
        sa.UniqueConstraint("content_id", "at_ms", name=op.f("uq_moment_picture_content_id_at_ms")),
    )

    op.create_table(
        "question_item",
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.Text(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("part_number", sa.Integer(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["question_id"], ["question.id"], name=op.f("fk_question_item_question_id_question")
        ),
        sa.PrimaryKeyConstraint("question_id", "subject_type", "subject_id", name=op.f("pk_question_item")),
    )

    op.create_table(
        "scan_check_source",
        sa.Column("check_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["check_id"], ["scan_check.id"], name=op.f("fk_scan_check_source_check_id_scan_check")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"], name=op.f("fk_scan_check_source_source_id_source")
        ),
        sa.PrimaryKeyConstraint("check_id", "source_id", name=op.f("pk_scan_check_source")),
    )

    op.create_table(
        "games_apart",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=False),
        sa.Column("other_game_id", sa.Uuid(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("game_id <> other_game_id", name=op.f("ck_games_apart_two_games")),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_games_apart_game_id_game")),
        sa.ForeignKeyConstraint(
            ["other_game_id"], ["game.id"], name=op.f("fk_games_apart_other_game_id_game")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_games_apart")),
    )

    op.create_table(
        "playthrough_list_seen",
        sa.Column("game_id", sa.Uuid(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_playthrough_list_seen_game_id_game")),
        sa.PrimaryKeyConstraint("game_id", name=op.f("pk_playthrough_list_seen")),
    )

    op.create_table(
        "waiting_answer",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=True),
        sa.Column("part_number", sa.Integer(), nullable=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("seen", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("first_event_id", sa.Uuid(), nullable=True),
        sa.Column("undoes_event_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("end_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('accept', 'refuse', 'confirm_year', 'undo')", name=op.f("ck_waiting_answer_kind")
        ),
        sa.CheckConstraint(
            "state IN ('waiting', 'carried_out', 'dropped', 'taken_back')",
            name=op.f("ck_waiting_answer_state"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["dataset.id"], name=op.f("fk_waiting_answer_dataset_id_dataset")
        ),
        sa.ForeignKeyConstraint(
            ["first_event_id"],
            ["activity_event.id"],
            name=op.f("fk_waiting_answer_first_event_id_activity_event"),
        ),
        sa.ForeignKeyConstraint(
            ["question_id"], ["question.id"], name=op.f("fk_waiting_answer_question_id_question")
        ),
        sa.ForeignKeyConstraint(
            ["undoes_event_id"],
            ["activity_event.id"],
            name=op.f("fk_waiting_answer_undoes_event_id_activity_event"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_waiting_answer")),
    )

    op.create_table(
        "file_off_list",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("list_name", sa.Text(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=True),
        sa.Column("problem", sa.Text(), nullable=True),
        sa.Column("taken_off_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "list_name IN ('missing', 'needs_a_look', 'failed_work')", name=op.f("ck_file_off_list_list_name")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_file_off_list_content_id_content")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_file_off_list_entry_id_entry")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_off_list")),
        sa.UniqueConstraint("entry_id", "list_name", name=op.f("uq_file_off_list_entry_id_list_name")),
    )

    op.create_table(
        "scan_folder",
        sa.Column("scan_run_id", sa.Uuid(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["scan_run_id"], ["scan_run.id"], name=op.f("fk_scan_folder_scan_run_id_scan_run")
        ),
        sa.PrimaryKeyConstraint("scan_run_id", "relative_path", name=op.f("pk_scan_folder")),
    )

    op.create_table(
        "refused_game",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("refused_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_refused_game_game_id_game")),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_refused_game_recording_id_recording")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refused_game")),
        sa.UniqueConstraint("recording_id", "title_key", name=op.f("uq_refused_game_recording_id_title_key")),
    )

    op.create_index(op.f("ix_backup_run_started_at"), "backup_run", ["started_at"])

    op.create_index(op.f("ix_question_state_kind_created_at"), "question", ["state", "kind", "created_at"])
    op.create_index(
        "uq_question_open_subject",
        "question",
        ["subject_key"],
        unique=True,
        postgresql_where=sa.text("state IN ('open', 'later')"),
    )

    op.create_index(op.f("ix_request_result_created_at"), "request_result", ["created_at"])

    op.create_index(op.f("ix_scan_check_continues_id"), "scan_check", ["continues_id"])

    op.create_index(
        "ix_search_text_surroundings_trigram",
        "search_text",
        ["surroundings"],
        postgresql_using="gin",
        postgresql_ops={"surroundings": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_search_text_words_trigram",
        "search_text",
        ["words"],
        postgresql_using="gin",
        postgresql_ops={"words": "gin_trgm_ops"},
    )

    op.create_index(
        op.f("ix_question_item_subject_type_subject_id"), "question_item", ["subject_type", "subject_id"]
    )

    op.create_index(op.f("ix_scan_check_source_source_id"), "scan_check_source", ["source_id"])

    op.create_index(op.f("ix_games_apart_game_id"), "games_apart", ["game_id"])
    op.create_index(op.f("ix_games_apart_other_game_id"), "games_apart", ["other_game_id"])
    op.create_index(
        "uq_games_apart_pair",
        "games_apart",
        [
            sa.literal_column("least(game_id, other_game_id)"),
            sa.literal_column("greatest(game_id, other_game_id)"),
        ],
        unique=True,
    )

    op.create_index(op.f("ix_waiting_answer_dataset_id"), "waiting_answer", ["dataset_id"])
    op.create_index(op.f("ix_waiting_answer_first_event_id"), "waiting_answer", ["first_event_id"])
    op.create_index(op.f("ix_waiting_answer_question_id"), "waiting_answer", ["question_id"])
    op.create_index(op.f("ix_waiting_answer_undoes_event_id"), "waiting_answer", ["undoes_event_id"])

    op.create_index(op.f("ix_file_off_list_content_id"), "file_off_list", ["content_id"])

    op.create_index(op.f("ix_refused_game_game_id"), "refused_game", ["game_id"])

    op.add_column("auth_session", sa.Column("end_reason", sa.Text(), nullable=True))

    op.add_column("companion_link", sa.Column("reason_code", sa.Text(), nullable=True))
    op.add_column("companion_link", sa.Column("reason_day", sa.Date(), nullable=True))
    op.add_column("companion_link", sa.Column("is_day_probable", sa.Boolean(), nullable=True))

    op.add_column("content_match", sa.Column("decision_event_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_content_match_decision_event_id"), "content_match", ["decision_event_id"])
    op.create_foreign_key(
        op.f("fk_content_match_decision_event_id_activity_event"),
        "content_match",
        "activity_event",
        ["decision_event_id"],
        ["id"],
    )

    op.add_column("copy_candidate", sa.Column("pictures_same", sa.Integer(), nullable=True))
    op.add_column("copy_candidate", sa.Column("pictures_different", sa.Integer(), nullable=True))
    op.add_column("copy_candidate", sa.Column("pictures_unclear", sa.Integer(), nullable=True))

    op.add_column("dataset", sa.Column("emptied_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("dataset", sa.Column("left_out_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("dataset", sa.Column("same_as_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_dataset_same_as_id"), "dataset", ["same_as_id"])
    op.create_foreign_key(op.f("fk_dataset_same_as_id_dataset"), "dataset", "dataset", ["same_as_id"], ["id"])

    op.add_column(
        "document_page",
        sa.Column("word_boxes", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )

    op.add_column("document_reading", sa.Column("tries", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("document_reading", sa.Column("last_tried_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("document_reading", sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("entry", sa.Column("left_out_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entry", sa.Column("listed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entry", sa.Column("same_as_id", sa.Uuid(), nullable=True))
    op.add_column("entry", sa.Column("set_aside_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_entry_same_as_id"), "entry", ["same_as_id"])
    op.create_foreign_key(op.f("fk_entry_same_as_id_entry"), "entry", "entry", ["same_as_id"], ["id"])

    op.add_column("game", sa.Column("title_set_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("game", sa.Column("cover_content_id", sa.Uuid(), nullable=True))
    op.add_column("game", sa.Column("cover_at_ms", sa.BigInteger(), nullable=True))
    op.add_column("game", sa.Column("cover_origin", sa.Text(), nullable=True))
    op.create_index(op.f("ix_game_cover_content_id"), "game", ["cover_content_id"])
    op.create_foreign_key(
        op.f("fk_game_cover_content_id_content"), "game", "content", ["cover_content_id"], ["id"]
    )

    op.add_column("game_alias", sa.Column("kind", sa.Text(), nullable=True))
    op.add_column("game_alias", sa.Column("set_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "game_alias", sa.Column("search_only", sa.Boolean(), nullable=False, server_default=sa.false())
    )

    op.add_column("image_info", sa.Column("has_location", sa.Boolean(), nullable=True))
    op.add_column("image_info", sa.Column("is_animated", sa.Boolean(), nullable=True))

    op.add_column("job", sa.Column("asked_event_id", sa.Uuid(), nullable=True))
    op.add_column("job", sa.Column("device_label", sa.Text(), nullable=True))
    op.add_column("job", sa.Column("auth_session_id", sa.Uuid(), nullable=True))
    op.add_column("job", sa.Column("waiting_reason", sa.Text(), nullable=True))
    op.create_index(op.f("ix_job_asked_event_id"), "job", ["asked_event_id"])
    op.create_index(op.f("ix_job_requested_by_finished_at"), "job", ["requested_by", "finished_at"])
    op.create_foreign_key(
        op.f("fk_job_asked_event_id_activity_event"), "job", "activity_event", ["asked_event_id"], ["id"]
    )

    op.add_column("media_probe", sa.Column("read_to_ms", sa.BigInteger(), nullable=True))

    op.add_column("periodic_slot", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("recording", sa.Column("no_game", sa.Text(), nullable=True))
    op.add_column("recording", sa.Column("taken_off_list_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "recording",
        sa.Column("play_choices", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )

    op.add_column("rendition", sa.Column("break_before_ms", sa.BigInteger(), nullable=True))
    op.add_column("rendition", sa.Column("same_anyway_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("scan_run", sa.Column("check_id", sa.Uuid(), nullable=True))
    op.add_column("scan_run", sa.Column("current_folder", sa.Text(), nullable=True))
    op.add_column("scan_run", sa.Column("tries", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("scan_run", sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_scan_run_check_id"), "scan_run", ["check_id"])
    op.create_foreign_key(
        op.f("fk_scan_run_check_id_scan_check"), "scan_run", "scan_check", ["check_id"], ["id"]
    )

    op.create_check_constraint(
        op.f("ck_auth_session_end_reason"),
        "auth_session",
        "end_reason IN ('sign_out', 'other_device', 'password_changed', 'password_reset')",
    )
    op.create_check_constraint(op.f("ck_game_cover_origin"), "game", "cover_origin IN ('suggested', 'owner')")
    op.create_check_constraint(
        op.f("ck_game_alias_kind"),
        "game_alias",
        "kind IN ('recognised', 'joined', 'confirmed', 'added', 'earlier_name')",
    )
    op.create_check_constraint(
        op.f("ck_recording_no_game"), "recording", "no_game IN ('not_a_game', 'not_known')"
    )
    op.create_check_constraint(
        op.f("ck_companion_link_reason_code"),
        "companion_link",
        "reason_code IN ('same_folder', 'folder_above', 'same_day', 'playthrough_folder')",
    )
    op.drop_constraint(op.f("ck_scan_run_state"), "scan_run", type_="check")
    op.create_check_constraint(
        op.f("ck_scan_run_state"),
        "scan_run",
        "state IN ('running', 'complete', 'incomplete', 'needs_confirmation', 'failed', 'cancelled', "
        "'queued', 'waiting', 'held')",
    )

    for statement in FILL:
        op.execute(statement)

    for table, column in (
        ("document_reading", "tries"),
        ("game_alias", "search_only"),
        ("scan_run", "tries"),
    ):
        op.alter_column(table, column, server_default=None)


def downgrade() -> None:
    raise NotImplementedError("This would lose the owner's decisions. Restore a backup instead.")
