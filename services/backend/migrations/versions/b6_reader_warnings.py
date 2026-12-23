"""Remembers which warnings of the PDF reader are about the file itself.

Revision ID: b6_reader_warnings
Revises: 0002_possible_moves
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b6_reader_warnings"
down_revision = "0002_possible_moves"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_info", sa.Column("reader_warnings", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_info", "reader_warnings")
