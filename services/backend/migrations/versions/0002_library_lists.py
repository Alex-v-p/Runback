"""Indexes for the library's lists and search, and undo for removed notes and saved searches.

Revision ID: 0002_library_lists
Revises: b6_text_recognition
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_library_lists"
down_revision = "b6_text_recognition"
branch_labels = None
depends_on = None

SHOWN = sa.text("presence = 'present' AND hidden_at IS NULL")


def upgrade() -> None:
    op.add_column("note", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("saved_search", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))

    op.create_index("ix_bookmark_entry_id", "bookmark", ["entry_id"])
    op.create_index("ix_bookmark_moment_id", "bookmark", ["moment_id"])
    op.create_index("ix_entry_folder_order", "entry", ["parent_id", "kind", "sort_key", "id"])
    op.create_index("ix_entry_shown_name", "entry", ["sort_key", "id"], postgresql_where=SHOWN)
    op.create_index("ix_entry_shown_added", "entry", ["first_seen_at", "id"], postgresql_where=SHOWN)
    op.create_index(
        "ix_entry_path_prefix",
        "entry",
        ["source_id", "relative_path"],
        postgresql_ops={"relative_path": "text_pattern_ops"},
    )
    op.create_index(
        "ix_entry_hidden",
        "entry",
        ["sort_key", "id"],
        postgresql_where=sa.text("hidden_at IS NOT NULL"),
    )
    op.create_index(
        "ix_document_page_text_trigram",
        "document_page",
        ["text"],
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )


def downgrade() -> None:
    # Without the column, notes and searches that the owner removed would come back.
    op.execute("DELETE FROM note WHERE deleted_at IS NOT NULL")
    op.execute("DELETE FROM saved_search WHERE deleted_at IS NOT NULL")

    op.drop_index("ix_document_page_text_trigram", table_name="document_page")
    op.drop_index("ix_entry_hidden", table_name="entry")
    op.drop_index("ix_entry_path_prefix", table_name="entry")
    op.drop_index("ix_entry_shown_added", table_name="entry")
    op.drop_index("ix_entry_shown_name", table_name="entry")
    op.drop_index("ix_entry_folder_order", table_name="entry")
    op.drop_index("ix_bookmark_moment_id", table_name="bookmark")
    op.drop_index("ix_bookmark_entry_id", table_name="bookmark")

    op.drop_column("saved_search", "deleted_at")
    op.drop_column("note", "deleted_at")
