"""All tables of the first milestone.

The schema is explained in docs/architecture/data-model.md.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

REJECT_ACTIVITY_CHANGES = """
CREATE FUNCTION reject_activity_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'activity_event is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'restrict_violation';
END
$$
"""

PROTECT_ACTIVITY = """
CREATE TRIGGER activity_event_append_only
BEFORE UPDATE OR DELETE ON activity_event
FOR EACH ROW EXECUTE FUNCTION reject_activity_event_change()
"""


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")

    op.create_table(
        "activity_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("actor_label", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column("target_label", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("changes", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=True),
        sa.Column("parent_event_id", sa.Uuid(), nullable=True),
        sa.Column("corrects_event_id", sa.Uuid(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("ai", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "actor_type IN ('owner', 'app', 'connector', 'ai')", name=op.f("ck_activity_event_actor_type")
        ),
        sa.CheckConstraint(
            "outcome IN ('succeeded', 'failed', 'cancelled', 'rejected', 'pending')",
            name=op.f("ck_activity_event_outcome"),
        ),
        sa.ForeignKeyConstraint(
            ["corrects_event_id"],
            ["activity_event.id"],
            name=op.f("fk_activity_event_corrects_event_id_activity_event"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_event_id"],
            ["activity_event.id"],
            name=op.f("fk_activity_event_parent_event_id_activity_event"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_event")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_activity_event_idempotency_key")),
    )
    op.create_index(
        op.f("ix_activity_event_corrects_event_id"), "activity_event", ["corrects_event_id"], unique=False
    )
    op.create_index(
        op.f("ix_activity_event_correlation_id"), "activity_event", ["correlation_id"], unique=False
    )
    op.create_index(
        op.f("ix_activity_event_occurred_at_id"), "activity_event", ["occurred_at", "id"], unique=False
    )
    op.create_index(
        op.f("ix_activity_event_parent_event_id"), "activity_event", ["parent_event_id"], unique=False
    )
    op.create_index(
        op.f("ix_activity_event_target_type_target_id_occurred_at"),
        "activity_event",
        ["target_type", "target_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "app_setting",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_setting")),
    )
    op.create_table(
        "auth_session",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("csrf_token_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client_label", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_session")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_session_token_hash")),
    )
    op.create_index(op.f("ix_auth_session_expires_at"), "auth_session", ["expires_at"], unique=False)
    op.create_table(
        "browse_state",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("state", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_browse_state")),
    )
    op.create_table(
        "content",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("media_kind", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("fingerprint_kind", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "fingerprint_kind IN ('full', 'sampled')", name=op.f("ck_content_fingerprint_kind")
        ),
        sa.CheckConstraint(
            "media_kind IN ('video', 'image', 'pdf', 'other')", name=op.f("ck_content_media_kind")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content")),
    )
    op.create_index(
        "ix_content_sampled_fingerprint",
        "content",
        ["size_bytes", "fingerprint"],
        unique=False,
        postgresql_where=sa.text("fingerprint_kind = 'sampled'"),
    )
    op.create_index(
        "uq_content_full_fingerprint",
        "content",
        ["size_bytes", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("fingerprint_kind = 'full'"),
    )
    op.create_table(
        "game",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_key", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_game_origin")),
        sa.ForeignKeyConstraint(["merged_into_id"], ["game.id"], name=op.f("fk_game_merged_into_id_game")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game")),
    )
    op.create_index(op.f("ix_game_merged_into_id"), "game", ["merged_into_id"], unique=False)
    op.create_index(op.f("ix_game_title_key"), "game", ["title_key"], unique=False)
    op.create_index(
        "ix_game_title_key_trigram",
        "game",
        ["title_key"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title_key": "gin_trgm_ops"},
    )
    op.create_table(
        "source",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("identity", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("health", sa.Text(), nullable=False),
        sa.Column("health_detail", sa.Text(), nullable=True),
        sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_complete_scan_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "health IN ('healthy', 'degraded', 'offline', 'denied', 'unverified', 'unknown')",
            name=op.f("ck_source_health"),
        ),
        sa.CheckConstraint("origin IN ('demo', 'configured')", name=op.f("ck_source_origin")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source")),
        sa.UniqueConstraint("key", name=op.f("uq_source_key")),
    )
    op.create_table(
        "job",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pause_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rerun_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_done", sa.Double(), nullable=True),
        sa.Column("progress_total", sa.Double(), nullable=True),
        sa.Column("progress_unit", sa.Text(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("result", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("correlation_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("target_type", sa.Text(), nullable=True),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "resource IN ('scan', 'media', 'cpu', 'ai', 'render')", name=op.f("ck_job_resource")
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'paused', 'succeeded', 'failed', 'cancelled')",
            name=op.f("ck_job_state"),
        ),
        sa.ForeignKeyConstraint(["parent_id"], ["job.id"], name=op.f("fk_job_parent_id_job")),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], name=op.f("fk_job_source_id_source")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job")),
    )
    op.create_index(op.f("ix_job_correlation_id"), "job", ["correlation_id"], unique=False)
    op.create_index(op.f("ix_job_parent_id"), "job", ["parent_id"], unique=False)
    op.create_index(op.f("ix_job_source_id_state"), "job", ["source_id", "state"], unique=False)
    op.create_index(op.f("ix_job_target_type_target_id"), "job", ["target_type", "target_id"], unique=False)
    op.create_index(
        op.f("ix_job_state_resource_priority_created_at"),
        "job",
        ["state", "resource", "priority", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_job_active_dedupe_key",
        "job",
        ["kind", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running', 'paused')"),
    )
    op.create_table(
        "login_attempt",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_key", sa.Text(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_attempt")),
    )
    op.create_index(
        op.f("ix_login_attempt_client_key_attempted_at"),
        "login_attempt",
        ["client_key", "attempted_at"],
        unique=False,
    )
    op.create_table(
        "owner",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_owner_single_owner")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_owner")),
    )
    op.create_table(
        "saved_search",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("scope", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("filters", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("sort", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_search")),
    )
    op.create_table(
        "content_match",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("other_content_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("content_id <> other_content_id", name=op.f("ck_content_match_two_contents")),
        sa.CheckConstraint(
            "reason IN ('possible_duplicate', 'possible_move')", name=op.f("ck_content_match_reason")
        ),
        sa.CheckConstraint(
            "state IN ('suggested', 'accepted', 'rejected')", name=op.f("ck_content_match_state")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_content_match_content_id_content")
        ),
        sa.ForeignKeyConstraint(
            ["other_content_id"], ["content.id"], name=op.f("fk_content_match_other_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_match")),
    )
    op.create_index(op.f("ix_content_match_content_id"), "content_match", ["content_id"], unique=False)
    op.create_index(
        op.f("ix_content_match_other_content_id"), "content_match", ["other_content_id"], unique=False
    )
    op.create_index(
        "uq_content_match_pair",
        "content_match",
        [
            "reason",
            sa.text("LEAST(content_id, other_content_id)"),
            sa.text("GREATEST(content_id, other_content_id)"),
        ],
        unique=True,
    )
    op.create_table(
        "copy_candidate",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("other_content_id", sa.Uuid(), nullable=False),
        sa.Column("relation", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("confidence", sa.REAL(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "relation IN ('same_timeline', 'excerpt', 'part')", name=op.f("ck_copy_candidate_relation")
        ),
        sa.CheckConstraint(
            "state IN ('suggested', 'accepted', 'rejected')", name=op.f("ck_copy_candidate_state")
        ),
        sa.CheckConstraint("content_id <> other_content_id", name=op.f("ck_copy_candidate_two_contents")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_copy_candidate_content_id_content")
        ),
        sa.ForeignKeyConstraint(
            ["other_content_id"], ["content.id"], name=op.f("fk_copy_candidate_other_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_copy_candidate")),
    )
    op.create_index(op.f("ix_copy_candidate_content_id"), "copy_candidate", ["content_id"], unique=False)
    op.create_index(
        op.f("ix_copy_candidate_other_content_id"), "copy_candidate", ["other_content_id"], unique=False
    )
    op.create_index(
        "uq_copy_candidate_pair",
        "copy_candidate",
        [
            "relation",
            sa.text("LEAST(content_id, other_content_id)"),
            sa.text("GREATEST(content_id, other_content_id)"),
        ],
        unique=True,
    )
    op.create_table(
        "dataset",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("identity", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("health", sa.Text(), nullable=False),
        sa.Column("health_detail", sa.Text(), nullable=True),
        sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_healthy_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_complete_scan_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "health IN ('healthy', 'degraded', 'offline', 'denied', 'unverified', 'unknown')",
            name=op.f("ck_dataset_health"),
        ),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], name=op.f("fk_dataset_source_id_source")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset")),
        sa.UniqueConstraint("source_id", "relative_path", name=op.f("uq_dataset_source_id_relative_path")),
    )
    op.create_table(
        "derived_asset",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("config_key", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("store", sa.Text(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("detail", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('thumbnail', 'seek_sheet', 'preview', 'page_image')", name=op.f("ck_derived_asset_kind")
        ),
        sa.CheckConstraint("state IN ('pending', 'ready', 'failed')", name=op.f("ck_derived_asset_state")),
        sa.CheckConstraint("store IN ('derived', 'cache')", name=op.f("ck_derived_asset_store")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_derived_asset_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_derived_asset")),
        sa.UniqueConstraint(
            "content_id", "kind", "config_key", name=op.f("uq_derived_asset_content_id_kind_config_key")
        ),
    )
    op.create_table(
        "document_info",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('ok', 'locked', 'damaged', 'unparsed')", name=op.f("ck_document_info_state")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_document_info_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", name=op.f("pk_document_info")),
    )
    op.create_table(
        "document_page",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_source", sa.Text(), nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple'::regconfig, text)", persisted=True),
            nullable=False,
        ),
        sa.CheckConstraint("text_source IN ('embedded', 'ocr')", name=op.f("ck_document_page_text_source")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_document_page_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_page")),
        sa.UniqueConstraint(
            "content_id", "page_number", name=op.f("uq_document_page_content_id_page_number")
        ),
    )
    op.create_index(
        "ix_document_page_search", "document_page", ["search"], unique=False, postgresql_using="gin"
    )
    op.create_table(
        "game_alias",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("alias_key", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_game_alias_origin")),
        sa.CheckConstraint(
            "state IN ('suggested', 'accepted', 'rejected')", name=op.f("ck_game_alias_state")
        ),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_game_alias_game_id_game")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game_alias")),
    )
    op.create_index(op.f("ix_game_alias_alias_key"), "game_alias", ["alias_key"], unique=False)
    op.create_index(op.f("ix_game_alias_game_id"), "game_alias", ["game_id"], unique=False)
    op.create_table(
        "image_info",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("orientation", sa.Integer(), nullable=True),
        sa.Column("taken_local", sa.DateTime(timezone=False), nullable=True),
        sa.Column("taken_utc_offset_minutes", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('ok', 'failed')", name=op.f("ck_image_info_state")),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_image_info_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", name=op.f("pk_image_info")),
    )
    op.create_table(
        "job_attempt",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("worker", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('succeeded', 'failed', 'retrying', 'cancelled', 'paused', 'interrupted', 'lost')",
            name=op.f("ck_job_attempt_outcome"),
        ),
        sa.ForeignKeyConstraint(["job_id"], ["job.id"], name=op.f("fk_job_attempt_job_id_job")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_attempt")),
        sa.UniqueConstraint("job_id", "number", name=op.f("uq_job_attempt_job_id_number")),
    )
    op.create_table(
        "job_checkpoint",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job.id"], name=op.f("fk_job_checkpoint_job_id_job")),
        sa.PrimaryKeyConstraint("job_id", "key", name=op.f("pk_job_checkpoint")),
    )
    op.create_table(
        "media_probe",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("container", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("start_offset_ms", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("rotation", sa.Integer(), nullable=True),
        sa.Column("frame_rate", sa.Double(), nullable=True),
        sa.Column("variable_frame_rate", sa.Boolean(), nullable=True),
        sa.Column("video_codec", sa.Text(), nullable=True),
        sa.Column("audio_track_count", sa.Integer(), nullable=True),
        sa.Column("streams", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("tags", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("tool_version", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("probed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'ok', 'partial', 'failed')", name=op.f("ck_media_probe_state")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_media_probe_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", name=op.f("pk_media_probe")),
    )
    op.create_table(
        "playback_position",
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("position_ms", sa.BigInteger(), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("finished", sa.Boolean(), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_playback_position_content_id_content")
        ),
        sa.PrimaryKeyConstraint("content_id", name=op.f("pk_playback_position")),
    )
    op.create_index(
        op.f("ix_playback_position_updated_at"), "playback_position", ["updated_at"], unique=False
    )
    op.create_table(
        "playthrough",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_playthrough_origin")),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_playthrough_game_id_game")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_playthrough")),
    )
    op.create_index(op.f("ix_playthrough_game_id"), "playthrough", ["game_id"], unique=False)
    op.create_table(
        "readable_range",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("start_ms", sa.BigInteger(), nullable=False),
        sa.Column("end_ms", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('readable', 'failed', 'unverified')", name=op.f("ck_readable_range_state")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_readable_range_content_id_content")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_readable_range")),
    )
    op.create_index(
        op.f("ix_readable_range_content_id_start_ms"),
        "readable_range",
        ["content_id", "start_ms"],
        unique=False,
    )
    op.create_table(
        "entry",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("path_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("name_key", sa.Text(), nullable=False),
        sa.Column("sort_key", sa.Text(collation="C"), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("extension", sa.Text(), nullable=True),
        sa.Column("media_kind", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_identity", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("presence", sa.Text(), nullable=False),
        sa.Column("access", sa.Text(), nullable=False),
        sa.Column("stability", sa.Text(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_generation", sa.Integer(), nullable=False),
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "access IN ('ok', 'denied', 'excluded', 'unreadable')", name=op.f("ck_entry_access")
        ),
        sa.CheckConstraint("kind IN ('directory', 'file')", name=op.f("ck_entry_kind")),
        sa.CheckConstraint(
            "media_kind IN ('video', 'image', 'pdf', 'other')", name=op.f("ck_entry_media_kind")
        ),
        sa.CheckConstraint("presence IN ('present', 'missing')", name=op.f("ck_entry_presence")),
        sa.CheckConstraint("stability IN ('stable', 'growing')", name=op.f("ck_entry_stability")),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_entry_content_id_content")),
        sa.ForeignKeyConstraint(["dataset_id"], ["dataset.id"], name=op.f("fk_entry_dataset_id_dataset")),
        sa.ForeignKeyConstraint(["parent_id"], ["entry.id"], name=op.f("fk_entry_parent_id_entry")),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], name=op.f("fk_entry_source_id_source")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_entry")),
    )
    op.create_index(
        "uq_entry_present_path",
        "entry",
        ["source_id", "relative_path"],
        unique=True,
        postgresql_where=sa.text("presence = 'present'"),
    )
    op.create_index(
        op.f("ix_entry_source_id_relative_path"), "entry", ["source_id", "relative_path"], unique=False
    )
    op.create_index(op.f("ix_entry_content_id"), "entry", ["content_id"], unique=False)
    op.create_index(
        op.f("ix_entry_dataset_id_last_seen_generation"),
        "entry",
        ["dataset_id", "last_seen_generation"],
        unique=False,
    )
    op.create_index(
        "ix_entry_name_key_trigram",
        "entry",
        ["name_key"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"name_key": "gin_trgm_ops"},
    )
    op.create_index(op.f("ix_entry_parent_id_sort_key"), "entry", ["parent_id", "sort_key"], unique=False)
    op.create_table(
        "recording",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=True),
        sa.Column("game_origin", sa.Text(), nullable=True),
        sa.Column("playthrough_id", sa.Uuid(), nullable=True),
        sa.Column("playthrough_origin", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("recorded_local", sa.DateTime(timezone=False), nullable=True),
        sa.Column("recorded_precision", sa.Text(), nullable=True),
        sa.Column("recorded_origin", sa.Text(), nullable=True),
        sa.Column("date_evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_recording_origin")),
        sa.CheckConstraint("game_origin IN ('suggested', 'owner')", name=op.f("ck_recording_game_origin")),
        sa.CheckConstraint(
            "playthrough_origin IN ('suggested', 'owner')", name=op.f("ck_recording_playthrough_origin")
        ),
        sa.CheckConstraint(
            "recorded_origin IN ('owner', 'file_name', 'year_folder')",
            name=op.f("ck_recording_recorded_origin"),
        ),
        sa.CheckConstraint(
            "recorded_precision IN ('year', 'month', 'day', 'minute', 'second')",
            name=op.f("ck_recording_recorded_precision"),
        ),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_recording_game_id_game")),
        sa.ForeignKeyConstraint(
            ["merged_into_id"], ["recording.id"], name=op.f("fk_recording_merged_into_id_recording")
        ),
        sa.ForeignKeyConstraint(
            ["playthrough_id"], ["playthrough.id"], name=op.f("fk_recording_playthrough_id_playthrough")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recording")),
    )
    op.create_index(op.f("ix_recording_game_id"), "recording", ["game_id"], unique=False)
    op.create_index(op.f("ix_recording_merged_into_id"), "recording", ["merged_into_id"], unique=False)
    op.create_index(op.f("ix_recording_playthrough_id"), "recording", ["playthrough_id"], unique=False)
    op.create_table(
        "scan_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_directories", sa.Integer(), nullable=False),
        sa.Column("seen_files", sa.Integer(), nullable=False),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("changed", sa.Integer(), nullable=False),
        sa.Column("missing", sa.Integer(), nullable=False),
        sa.Column("moved", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("detail", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "state IN ('running', 'complete', 'incomplete', 'needs_confirmation', 'failed', 'cancelled')",
            name=op.f("ck_scan_run_state"),
        ),
        sa.ForeignKeyConstraint(["dataset_id"], ["dataset.id"], name=op.f("fk_scan_run_dataset_id_dataset")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scan_run")),
    )
    op.create_index(
        op.f("ix_scan_run_dataset_id_started_at"), "scan_run", ["dataset_id", "started_at"], unique=False
    )
    op.create_table(
        "moment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("start_ms", sa.BigInteger(), nullable=False),
        sa.Column("end_ms", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_moment_origin")),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_moment_content_id_content")),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_moment_recording_id_recording")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_moment")),
    )
    op.create_index(op.f("ix_moment_content_id_start_ms"), "moment", ["content_id", "start_ms"], unique=False)
    op.create_index(op.f("ix_moment_recording_id"), "moment", ["recording_id"], unique=False)
    op.create_table(
        "bookmark",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("moment_id", sa.Uuid(), nullable=True),
        sa.Column("entry_id", sa.Uuid(), nullable=True),
        sa.Column("content_id", sa.Uuid(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("num_nonnulls(moment_id, entry_id) = 1", name=op.f("ck_bookmark_one_target")),
        sa.CheckConstraint(
            "page_number IS NULL OR (page_number >= 1 AND entry_id IS NOT NULL AND content_id IS NOT NULL)",
            name=op.f("ck_bookmark_page_of_a_file"),
        ),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_bookmark_content_id_content")),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_bookmark_entry_id_entry")),
        sa.ForeignKeyConstraint(["moment_id"], ["moment.id"], name=op.f("fk_bookmark_moment_id_moment")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bookmark")),
    )
    op.create_index(op.f("ix_bookmark_content_id"), "bookmark", ["content_id"], unique=False)
    op.create_index(
        "uq_bookmark_live_entry",
        "bookmark",
        ["entry_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND page_number IS NULL"),
    )
    op.create_index(
        "uq_bookmark_live_page",
        "bookmark",
        ["entry_id", "content_id", "page_number"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND page_number IS NOT NULL"),
    )
    op.create_index(
        "uq_bookmark_live_moment",
        "bookmark",
        ["moment_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "companion_link",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=True),
        sa.Column("playthrough_id", sa.Uuid(), nullable=True),
        sa.Column("recording_id", sa.Uuid(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_companion_link_origin")),
        sa.CheckConstraint(
            "state IN ('suggested', 'accepted', 'rejected')", name=op.f("ck_companion_link_state")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_companion_link_entry_id_entry")),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_companion_link_game_id_game")),
        sa.ForeignKeyConstraint(
            ["playthrough_id"], ["playthrough.id"], name=op.f("fk_companion_link_playthrough_id_playthrough")
        ),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_companion_link_recording_id_recording")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_companion_link")),
    )
    op.create_index(op.f("ix_companion_link_entry_id"), "companion_link", ["entry_id"], unique=False)
    op.create_index(op.f("ix_companion_link_game_id"), "companion_link", ["game_id"], unique=False)
    op.create_index(
        op.f("ix_companion_link_playthrough_id"), "companion_link", ["playthrough_id"], unique=False
    )
    op.create_index(op.f("ix_companion_link_recording_id"), "companion_link", ["recording_id"], unique=False)
    op.create_table(
        "entry_content",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "reason IN ('first_seen', 'replaced', 'moved')", name=op.f("ck_entry_content_reason")
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["content.id"], name=op.f("fk_entry_content_content_id_content")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_entry_content_entry_id_entry")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_entry_content")),
    )
    op.create_index(op.f("ix_entry_content_content_id"), "entry_content", ["content_id"], unique=False)
    op.create_index(
        op.f("ix_entry_content_entry_id_valid_from"),
        "entry_content",
        ["entry_id", "valid_from"],
        unique=False,
    )
    op.create_table(
        "game_rule",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("pattern", sa.Text(), nullable=True),
        sa.Column("recording_id", sa.Uuid(), nullable=True),
        sa.Column("entry_id", sa.Uuid(), nullable=True),
        sa.Column("game_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "scope IN ('folder', 'pattern', 'recording', 'entry')", name=op.f("ck_game_rule_scope")
        ),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_game_rule_entry_id_entry")),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_game_rule_game_id_game")),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_game_rule_recording_id_recording")
        ),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], name=op.f("fk_game_rule_source_id_source")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game_rule")),
    )
    op.create_index(op.f("ix_game_rule_entry_id"), "game_rule", ["entry_id"], unique=False)
    op.create_index(op.f("ix_game_rule_game_id"), "game_rule", ["game_id"], unique=False)
    op.create_index(op.f("ix_game_rule_recording_id"), "game_rule", ["recording_id"], unique=False)
    op.create_index(op.f("ix_game_rule_source_id"), "game_rule", ["source_id"], unique=False)
    op.create_table(
        "note",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=True),
        sa.Column("entry_id", sa.Uuid(), nullable=True),
        sa.Column("recording_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(content_id, entry_id, recording_id) >= 1", name=op.f("ck_note_has_target")
        ),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_note_content_id_content")),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_note_entry_id_entry")),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_note_recording_id_recording")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_note")),
    )
    op.create_index(op.f("ix_note_content_id"), "note", ["content_id"], unique=False)
    op.create_index(op.f("ix_note_entry_id"), "note", ["entry_id"], unique=False)
    op.create_index(op.f("ix_note_recording_id"), "note", ["recording_id"], unique=False)
    op.create_table(
        "opened_item",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("position", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_opened_item_entry_id_entry")),
        sa.PrimaryKeyConstraint("entry_id", name=op.f("pk_opened_item")),
    )
    op.create_index(op.f("ix_opened_item_opened_at"), "opened_item", ["opened_at"], unique=False)
    op.create_table(
        "rendition",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", sa.Uuid(), nullable=False),
        sa.Column("content_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("part_index", sa.Integer(), nullable=False),
        sa.Column("offset_ms", sa.BigInteger(), nullable=True),
        sa.Column("alignment", sa.Text(), nullable=False),
        sa.Column("link_state", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "alignment IN ('unverified', 'verified', 'rejected')", name=op.f("ck_rendition_alignment")
        ),
        sa.CheckConstraint("link_state IN ('suggested', 'accepted')", name=op.f("ck_rendition_link_state")),
        sa.CheckConstraint(
            "role IN ('original', 'copy', 'excerpt', 'unknown')", name=op.f("ck_rendition_role")
        ),
        sa.ForeignKeyConstraint(["content_id"], ["content.id"], name=op.f("fk_rendition_content_id_content")),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recording.id"], name=op.f("fk_rendition_recording_id_recording")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rendition")),
        sa.UniqueConstraint("content_id", name=op.f("uq_rendition_content_id")),
    )
    op.create_index(op.f("ix_rendition_recording_id"), "rendition", ["recording_id"], unique=False)
    op.create_table(
        "scan_error",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_run_id", sa.Uuid(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["scan_run_id"], ["scan_run.id"], name=op.f("fk_scan_error_scan_run_id_scan_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scan_error")),
    )
    op.create_index(op.f("ix_scan_error_scan_run_id"), "scan_error", ["scan_run_id"], unique=False)
    op.create_table(
        "game_assignment",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("game_id", sa.Uuid(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("confidence", sa.REAL(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column("rule_id", sa.Uuid(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("origin IN ('suggested', 'owner')", name=op.f("ck_game_assignment_origin")),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"], name=op.f("fk_game_assignment_entry_id_entry")),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], name=op.f("fk_game_assignment_game_id_game")),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["game_rule.id"], name=op.f("fk_game_assignment_rule_id_game_rule")
        ),
        sa.PrimaryKeyConstraint("entry_id", name=op.f("pk_game_assignment")),
    )
    op.create_index(op.f("ix_game_assignment_game_id"), "game_assignment", ["game_id"], unique=False)
    op.create_index(op.f("ix_game_assignment_rule_id"), "game_assignment", ["rule_id"], unique=False)

    op.execute(REJECT_ACTIVITY_CHANGES)
    op.execute(PROTECT_ACTIVITY)


def downgrade() -> None:
    raise NotImplementedError("This would delete the whole library. Restore a backup instead.")
