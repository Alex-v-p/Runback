from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import ActorType, one_of
from runback.core.ids import new_id

Outcome = Literal["succeeded", "failed", "cancelled", "rejected", "pending"]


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
    source: Mapped[str] = mapped_column(Text)
    correlation_id: Mapped[UUID | None]
    parent_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    corrects_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    ai: Mapped[Json | None]

    __table_args__ = (
        one_of("actor_type", ActorType),
        one_of("outcome", Outcome),
        Index(None, "occurred_at", "id"),
        Index(None, "target_type", "target_id", "occurred_at"),
        Index(None, "correlation_id"),
    )
