"""What the owner makes while browsing. It hangs on content, recordings or entries, never on a path."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.ids import new_id
from runback.library import indexes as indexes  # Registers them with the tables they are on.

# Which bookmarks on a file or page count as being there. One that was left behind in an earlier version of
# the file does not, so that the owner can mark that version again when it comes back.
LIVE_ON_FILE = (
    "deleted_at IS NULL AND left_behind_at IS NULL AND entry_id IS NOT NULL AND page_number IS NULL"
)
LIVE_ON_PAGE = "deleted_at IS NULL AND left_behind_at IS NULL AND page_number IS NOT NULL"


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
    funny: Mapped[bool] = mapped_column(default=False)
    # A copy made for a new version of the file keeps the first `created_at`. The earlier one gets
    # `left_behind_at`, also when it was not copied, and is then in no list and no count.
    copied_from_id: Mapped[UUID | None] = mapped_column(ForeignKey("bookmark.id"), index=True)
    left_behind_at: Mapped[datetime | None]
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
            "content_id",
            unique=True,
            # Without a content the file was not checked yet, and one such bookmark is enough.
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(LIVE_ON_FILE),
        ),
        Index(
            "uq_bookmark_live_page",
            "entry_id",
            "content_id",
            "page_number",
            unique=True,
            postgresql_where=text(LIVE_ON_PAGE),
        ),
    )


class PlaybackPosition(Base):
    __tablename__ = "playback_position"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    position_ms: Mapped[int] = mapped_column(BigInteger)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    finished: Mapped[bool] = mapped_column(default=False)
    # The furthest second that was played, for a video whose length nobody knows.
    furthest_ms: Mapped[int | None] = mapped_column(BigInteger)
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
    playthrough_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    # Where it hung before a join or a carry over: `{"kind": ..., "name": ...}` with the name of then.
    came_from: Mapped[Json | None]
    copied_from_id: Mapped[UUID | None] = mapped_column(ForeignKey("note.id"), index=True)
    left_behind_at: Mapped[datetime | None]
    # While the owner works on it: the text of before and since when. The history gets one event for it,
    # which may be written later by the app, so the browser is kept here as well.
    body_before: Mapped[str | None] = mapped_column(Text)
    edit_started_at: Mapped[datetime | None]
    edit_device_label: Mapped[str | None] = mapped_column(Text)
    edit_auth_session_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # Removed by the owner, who can undo it.
    deleted_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(content_id, entry_id, recording_id, playthrough_id) >= 1", name="has_target"
        ),
    )


class SavedSearch(Base):
    __tablename__ = "saved_search"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(Text)
    words: Mapped[str | None] = mapped_column(Text)
    # The one place it looks in, `{"kind": "folder", "id": ...}`, apart from the same thing as a filter.
    place: Mapped[Json | None]
    # The kind of result, such as "video" or "note".
    kind: Mapped[str | None] = mapped_column(Text)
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


class SearchText(Base):
    """What search compares with, per thing that can be found: its own words, and those around it.

    Recomputable. Renewed after a rename, a move, or another game or playthrough.
    """

    __tablename__ = "search_text"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    # What `target_id` is: a file, folder, game, bookmark, note or page. No foreign key, so one table serves
    # all of them.
    target_type: Mapped[str] = mapped_column(Text)
    target_id: Mapped[UUID]
    # Every word start has a space before it, so that a trigram index finds the start of a word.
    words: Mapped[str] = mapped_column(Text)
    # Digits of neighbouring numbers together: 2025-08-14 is also 20250814.
    numbers: Mapped[str] = mapped_column(Text, default="")
    # The file name extension. It only counts when typed in full.
    ending: Mapped[str | None] = mapped_column(Text)
    # The words of its folders, game and playthrough.
    surroundings: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (
        UniqueConstraint("target_type", "target_id"),
        Index(
            "ix_search_text_words_trigram",
            "words",
            postgresql_using="gin",
            postgresql_ops={"words": "gin_trgm_ops"},
        ),
        Index(
            "ix_search_text_surroundings_trigram",
            "surroundings",
            postgresql_using="gin",
            postgresql_ops={"surroundings": "gin_trgm_ops"},
        ),
    )
