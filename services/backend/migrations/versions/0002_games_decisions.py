"""What the games slice remembers besides the first tables.

Adds nullable columns and a table: existing recordings count as new until the owner reviews them.
A pair of possible copies now has one row, whatever the relation. Of several rows, the one the owner
decided on last stays.

Revision ID: 0002_games_decisions
Revises: 0002_library_lists
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_games_decisions"
down_revision = "0002_library_lists"
branch_labels = None
depends_on = None

NEW_REFERENCES = (
    ("playthrough", "folder_entry_id", "entry"),
    ("game_rule", "content_id", "content"),
    ("rendition", "home_recording_id", "recording"),
)

PAIR = ("LEAST(content_id, other_content_id)", "GREATEST(content_id, other_content_id)")

REMOVE_DOUBLE_PAIRS = f"""
    DELETE FROM copy_candidate WHERE id IN (
        SELECT id FROM (
            SELECT id, row_number() OVER (
                PARTITION BY {", ".join(PAIR)}
                ORDER BY state = 'suggested', decided_at DESC NULLS LAST, id
            ) AS place
            FROM copy_candidate
        ) AS ranked
        WHERE place > 1
    )
"""


def upgrade() -> None:
    op.add_column("game", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("playthrough", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("recording", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "recording",
        sa.Column("game_evidence", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )

    for table, column, target in NEW_REFERENCES:
        op.add_column(table, sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(op.f(f"fk_{table}_{column}_{target}"), table, target, [column], ["id"])
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column])

    op.create_table(
        "dismissed_suggestion",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_dismissed_suggestion")),
    )

    op.add_column(
        "copy_candidate",
        sa.Column("merged", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.execute(REMOVE_DOUBLE_PAIRS)
    op.drop_index("uq_copy_candidate_pair", table_name="copy_candidate")
    op.create_index("uq_copy_candidate_pair", "copy_candidate", [sa.text(part) for part in PAIR], unique=True)


def downgrade() -> None:
    op.drop_index("uq_copy_candidate_pair", table_name="copy_candidate")
    op.create_index(
        "uq_copy_candidate_pair",
        "copy_candidate",
        ["relation", *(sa.text(part) for part in PAIR)],
        unique=True,
    )
    op.drop_column("copy_candidate", "merged")
    op.drop_table("dismissed_suggestion")

    for table, column, target in reversed(NEW_REFERENCES):
        op.drop_index(op.f(f"ix_{table}_{column}"), table_name=table)
        op.drop_constraint(op.f(f"fk_{table}_{column}_{target}"), table, type_="foreignkey")
        op.drop_column(table, column)

    op.drop_column("recording", "game_evidence")
    op.drop_column("recording", "reviewed_at")
    op.drop_column("playthrough", "removed_at")
    op.drop_column("game", "removed_at")
