from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import ActorType, one_of
from runback.core.ids import new_id

# "rejected" is only the owner's no. ASSUMPTION(activity-12): a direct no to a question, so not taking
# something apart later. "pending" waits for the owner, for work, or for a source to come back.
Outcome = Literal["succeeded", "failed", "cancelled", "rejected", "pending"]
# Where an answer was given, or what it was about: a second kind on top of that of the action.
Mark = Literal["new-files", "check-up"]

# The outcomes of something that was really done, and can be undone. The owner's no is one as well.
CARRIED_OUT: tuple[Outcome, ...] = ("succeeded", "rejected")


class ActivityEvent(Base):
    """Append-only: database triggers reject UPDATE, DELETE and TRUNCATE. A correction is a new event."""

    __tablename__ = "activity_event"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    occurred_at: Mapped[datetime] = mapped_column(default=clock.now)
    actor_type: Mapped[ActorType] = mapped_column(Text)
    # Which connector or AI capability; empty for the owner and the app itself.
    actor_label: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(Text)
    target_label: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[Outcome] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    changes: Mapped[Json | None]
    # The file, recording, game, playthrough, folder, year and source it was about, with the names of that
    # moment: `activity.context`. History is never changed, so this cannot be added later.
    context: Mapped[Json | None]
    # What a sentence about this event needs besides `changes`. Never compared by undo.
    facts: Mapped[Json | None]
    marks: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    source: Mapped[str] = mapped_column(Text)
    # The browser it was done in, such as "Firefox on Linux", and its sign-in. No foreign key: a sign-in
    # that ended may be cleaned up, while history stays.
    device_label: Mapped[str | None] = mapped_column(Text)
    auth_session_id: Mapped[UUID | None]
    correlation_id: Mapped[UUID | None]
    parent_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    corrects_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    # The question that this event answers, or the absence that ended with it. Not an undo or correction.
    answers_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    ai: Mapped[Json | None]

    __table_args__ = (
        one_of("actor_type", ActorType),
        one_of("outcome", Outcome),
        Index(None, "occurred_at", "id"),
        Index(None, "target_type", "target_id", "occurred_at"),
        Index(None, "correlation_id"),
        # For `context @> '{"game": {"id": ...}}'`.
        Index(
            "ix_activity_event_context",
            "context",
            postgresql_using="gin",
            postgresql_ops={"context": "jsonb_path_ops"},
        ),
    )
