"""What the owner makes while browsing. It hangs on content, recordings or entries, never on a path."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.ids import new_id
from runback.library import indexes as indexes  # Registers them with the tables they are on.


class Bookmark(Base):
    """The owner's mark on a moment, a whole file or one page of a PDF.

    For a moment, the title and note are on the moment itself. A page is marked in one version of the
    file (`content_id`), so the mark does not drift when the bytes at that path change.
    """

    __tablename__ = "bookmark"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    # Plain indexes besides the partial ones below: foreign key checks and undo also see removed rows.
    moment_id: Mapped[UUID | None] = mapped_column(ForeignKey("moment.id"), index=True)
    entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    # Starts at 1, like `document_page.page_number`.
    page_number: Mapped[int | None]
    title: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    deleted_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("num_nonnulls(moment_id, entry_id) = 1", name="one_target"),
        CheckConstraint(
            "page_number IS NULL OR (page_number >= 1 AND entry_id IS NOT NULL AND content_id IS NOT NULL)",
            name="page_of_a_file",
        ),
        Index(
            "uq_bookmark_live_moment", "moment_id", unique=True, postgresql_where=text("deleted_at IS NULL")
        ),
        Index(
            "uq_bookmark_live_entry",
            "entry_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND page_number IS NULL"),
        ),
        Index(
            "uq_bookmark_live_page",
            "entry_id",
            "content_id",
            "page_number",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND page_number IS NOT NULL"),
        ),
    )


class PlaybackPosition(Base):
    __tablename__ = "playback_position"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    position_ms: Mapped[int] = mapped_column(BigInteger)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    finished: Mapped[bool] = mapped_column(default=False)
    # Taken out of "continue watching" by the owner; the position itself stays.
    dismissed_at: Mapped[datetime | None]
    # When the owner was there. No `onupdate`: the latest position among copies wins, so dismissing
    # an old one must not make it the latest.
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, index=True)


class OpenedItem(Base):
    __tablename__ = "opened_item"

    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"), primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(default=clock.now, index=True)
    # Where the owner left off in something without a timeline, such as the last page of a PDF.
    position: Mapped[Json | None]


class Note(Base):
    __tablename__ = "note"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    recording_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # Removed by the owner, who can undo it.
    deleted_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("num_nonnulls(content_id, entry_id, recording_id) >= 1", name="has_target"),
    )


class SavedSearch(Base):
    __tablename__ = "saved_search"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(Text)
    scope: Mapped[Json | None]
    filters: Mapped[Json | None]
    sort: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # Removed by the owner, who can undo it.
    deleted_at: Mapped[datetime | None]


class BrowseState(Base):
    __tablename__ = "browse_state"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[Json]
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
