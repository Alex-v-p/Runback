"""History also refuses TRUNCATE, and its triggers fire in replica sessions too.

Revision ID: 0002_activity_no_truncate
Revises: 0002_auth_known_devices
"""

from alembic import op

revision = "0002_activity_no_truncate"
down_revision = "0002_auth_known_devices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The function of 0001 names the operation, so it serves TRUNCATE as well.
    op.execute(
        "CREATE TRIGGER activity_event_no_truncate BEFORE TRUNCATE ON activity_event "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_activity_event_change()"
    )
    # ALWAYS: `session_replication_role = replica` would otherwise switch the triggers off.
    op.execute("ALTER TABLE activity_event ENABLE ALWAYS TRIGGER activity_event_no_truncate")
    op.execute("ALTER TABLE activity_event ENABLE ALWAYS TRIGGER activity_event_append_only")


def downgrade() -> None:
    op.execute("ALTER TABLE activity_event ENABLE TRIGGER activity_event_append_only")
    op.execute("DROP TRIGGER activity_event_no_truncate ON activity_event")
