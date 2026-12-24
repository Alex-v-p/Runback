from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base
from runback.core.enums import Origin, one_of
from runback.core.ids import new_id


class Moment(Base):
    """A position or interval in a recording, stored once however many features use it.

    Positions are on the timeline of `content_id`: the copy in which the moment was marked.
    """

    __tablename__ = "moment"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    recording_id: Mapped[UUID] = mapped_column(ForeignKey("recording.id"), index=True)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    start_ms: Mapped[int] = mapped_column(BigInteger)
    end_ms: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    funny: Mapped[bool] = mapped_column(default=False)
    # As in `library.models.Bookmark`.
    copied_from_id: Mapped[UUID | None] = mapped_column(ForeignKey("moment.id"), index=True)
    left_behind_at: Mapped[datetime | None]
    origin: Mapped[Origin] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    deleted_at: Mapped[datetime | None]

    __table_args__ = (one_of("origin", Origin), Index(None, "content_id", "start_ms"))
