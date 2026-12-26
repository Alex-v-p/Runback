"""Possible moves name their two files, and a file that was recognised later points at the first one.

Revision ID: 0002_possible_moves
Revises: 0002_media_details
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_possible_moves"
down_revision = "0002_media_details"
branch_labels = None
depends_on = None

PAIR = [
    sa.text("LEAST(content_id, other_content_id)"),
    sa.text("GREATEST(content_id, other_content_id)"),
]
ENTRY_PAIR = [
    sa.text("LEAST(entry_id, other_entry_id)"),
    sa.text("GREATEST(entry_id, other_entry_id)"),
]


def upgrade() -> None:
    op.add_column("entry", sa.Column("joined_into_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_entry_joined_into_id_entry"), "entry", "entry", ["joined_into_id"], ["id"])
    op.create_index(op.f("ix_entry_joined_into_id"), "entry", ["joined_into_id"])

    for column in ("entry_id", "other_entry_id"):
        op.add_column("content_match", sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_content_match_{column}_entry"), "content_match", "entry", [column], ["id"]
        )
        op.create_index(op.f(f"ix_content_match_{column}"), "content_match", [column])

    # Two files with fully compared, equal bytes share one content, so a move between them does too.
    op.drop_constraint(op.f("ck_content_match_two_contents"), "content_match", type_="check")
    op.create_check_constraint(
        op.f("ck_content_match_two_files"),
        "content_match",
        "content_id <> other_content_id OR COALESCE(entry_id <> other_entry_id, false)",
    )
    op.drop_index("uq_content_match_pair", "content_match")
    op.create_index(
        "uq_content_match_pair",
        "content_match",
        ["reason", *PAIR, *ENTRY_PAIR],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    raise NotImplementedError("This would lose the owner's decisions. Restore a backup instead.")
