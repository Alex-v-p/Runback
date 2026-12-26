from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import DDL, Computed, ForeignKey, Index, Text, event, func, literal_column, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.activity.functions import FUNCTIONS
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
    # The words by which it is found, worked out by the database: `activity.functions`.
    search_text: Mapped[str | None] = mapped_column(
        Text,
        Computed(
            "activity_search_text(summary, target_label, device_label, changes, context, facts)",
            persisted=True,
        ),
        deferred=True,
    )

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
        Index(
            "ix_activity_event_search",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
        # Which events changed a field: `changes ?| array['recording:<id>.title']`.
        Index("ix_activity_event_changes", "changes", postgresql_using="gin"),
        Index(
            "ix_activity_event_facts",
            "facts",
            postgresql_using="gin",
            postgresql_ops={"facts": "jsonb_path_ops"},
        ),
        Index(
            "ix_activity_event_marks",
            "marks",
            postgresql_using="gin",
            postgresql_ops={"marks": "jsonb_path_ops"},
        ),
        # The operator class lets LIKE 'game.%' use it in any collation.
        Index(
            "ix_activity_event_action",
            "action",
            "occurred_at",
            postgresql_ops={"action": "text_pattern_ops"},
        ),
        Index("ix_activity_event_outcome", "outcome", "occurred_at"),
        Index("ix_activity_event_actor", "actor_type", "occurred_at"),
        # The list without filters, past the thousands of parts that one check can have.
        Index(
            "ix_activity_event_tasks",
            "occurred_at",
            "id",
            postgresql_where=text("parent_event_id IS NULL"),
        ),
    )


# The games, playthroughs and recordings that a change leads to: `facts -> 'names' ? 'game:<id>'`.
Index(
    "ix_activity_event_names",
    ActivityEvent.facts.op("->")(literal_column("'names'")),
    postgresql_using="gin",
)
Index("ix_activity_event_recording", ActivityEvent.context.op("#>>")(literal_column("'{recording,id}'")))
Index("ix_activity_event_reference", func.activity_reference(ActivityEvent.correlation_id))


def _make_functions_first() -> None:
    """The migration makes them as well; this is for a database made from the models."""
    for statement in ("CREATE EXTENSION IF NOT EXISTS unaccent", *FUNCTIONS):
        # DDL fills in percent signs, which the patterns have.
        event.listen(ActivityEvent.__table__, "before_create", DDL(statement.replace("%", "%%")))  # type: ignore[no-untyped-call]


_make_functions_first()
