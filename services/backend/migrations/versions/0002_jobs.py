"""Jobs that may not run at the same time, who asked for a rerun, and the time slots of periodic jobs.

Revision ID: 0002_jobs
Revises: 0002_activity_no_truncate
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_jobs"
down_revision = "0002_activity_no_truncate"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job", sa.Column("exclusive_key", sa.Text(), nullable=True))
    op.add_column(
        "job",
        sa.Column("rerun_request", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )
    op.create_index(op.f("ix_job_exclusive_key"), "job", ["exclusive_key"], unique=False)
    op.create_index(
        "uq_job_running_exclusive_key",
        "job",
        ["exclusive_key"],
        unique=True,
        postgresql_where=sa.text("state = 'running'"),
    )
    op.create_index(op.f("ix_job_kind_dedupe_key"), "job", ["kind", "dedupe_key"], unique=False)
    op.create_table(
        "periodic_slot",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("slot_start", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("kind", "target_key", name=op.f("pk_periodic_slot")),
    )


def downgrade() -> None:
    op.drop_table("periodic_slot")
    op.drop_index(op.f("ix_job_kind_dedupe_key"), table_name="job")
    op.drop_index("uq_job_running_exclusive_key", table_name="job")
    op.drop_index(op.f("ix_job_exclusive_key"), table_name="job")
    op.drop_column("job", "rerun_request")
    op.drop_column("job", "exclusive_key")
