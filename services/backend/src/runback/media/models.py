"""What is known about a video, the files made from it, and the pictures the owner took from it."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import one_of
from runback.core.ids import new_id

ProbeState = Literal["pending", "ok", "partial", "failed"]
RangeState = Literal["readable", "failed", "unverified"]
AssetKind = Literal["thumbnail", "seek_sheet", "preview", "page_image", "sound_track", "subtitles"]
AssetState = Literal["pending", "ready", "failed"]
AssetStore = Literal["derived", "cache"]
DurationSource = Literal["video_stream", "container"]
# What the database allows. Nothing uses "measured" yet: the length was found by playing to the real end or by
# reading everything. The slice that does adds it to `DurationSource`, which is part of the API.
StoredDurationSource = Literal["video_stream", "container", "measured"]


class MediaProbe(Base):
    __tablename__ = "media_probe"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    state: Mapped[ProbeState] = mapped_column(Text, default="pending")
    container: Mapped[str | None] = mapped_column(Text)
    # An unknown duration is valid.
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    # The length the picture states for itself, or else that of the whole file.
    duration_source: Mapped[DurationSource | None] = mapped_column(Text)
    # How far a check read, while the length is unknown.
    read_to_ms: Mapped[int | None] = mapped_column(BigInteger)
    start_offset_ms: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    rotation: Mapped[int | None]
    frame_rate: Mapped[float | None]
    variable_frame_rate: Mapped[bool | None]
    video_codec: Mapped[str | None] = mapped_column(Text)
    audio_track_count: Mapped[int | None]
    streams: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Marks that the file itself holds, apart from the owner's bookmarks: start_ms, end_ms, title.
    chapters: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    tags: Mapped[Json | None]
    tool_version: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    probed_at: Mapped[datetime | None]
    # The last job that decodes everything. Not a foreign key: old jobs may be cleaned up.
    full_check_job_id: Mapped[UUID | None]
    full_checked_at: Mapped[datetime | None]

    __table_args__ = (one_of("state", ProbeState), one_of("duration_source", StoredDurationSource))


class ReadableRange(Base):
    """What a decoder really read. A declared duration is never proof of a readable ending."""

    __tablename__ = "readable_range"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    start_ms: Mapped[int] = mapped_column(BigInteger)
    end_ms: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[RangeState] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("state", RangeState), Index(None, "content_id", "start_ms"))


class DerivedAsset(Base):
    """A file that was made from a content and can be made again.

    There can be two previews with the same key, when a new one holds less than the one before. `detail`
    says what each holds: its sound track, and the parts that are left out.
    """

    __tablename__ = "derived_asset"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    kind: Mapped[AssetKind] = mapped_column(Text)
    config_key: Mapped[str] = mapped_column(Text)
    # Tells previews with the same key apart. Everything else has only number 1.
    number: Mapped[int] = mapped_column(default=1)
    # The one that plays. A second preview starts as not chosen.
    is_chosen: Mapped[bool] = mapped_column(default=True)
    state: Mapped[AssetState] = mapped_column(Text, default="pending")
    store: Mapped[AssetStore] = mapped_column(Text)
    # Relative to the store; empty until the file is ready.
    relative_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    detail: Mapped[Json | None]
    # The file that was really read for it, for the note beside it: what the other columns do not tell, such
    # as the numbers of the file and its year, and its name, size and time of change then. Never a folder or
    # a path. NULL: not known.
    made_from: Mapped[Json | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    # The first request. `made_at` is when the present file was ready, empty when that is not known.
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    made_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("kind", AssetKind),
        one_of("state", AssetState),
        one_of("store", AssetStore),
        UniqueConstraint("content_id", "kind", "config_key", "number"),
        Index(
            "uq_derived_asset_chosen",
            "content_id",
            "kind",
            "config_key",
            unique=True,
            postgresql_where=text("is_chosen"),
        ),
    )


class SavedFrame(Base):
    """One picture of a video at full size, asked for by the owner.

    A kept one lives in the `saved` store and cannot be rebuilt once the recording is gone. One that
    was only meant to be downloaded lives in the cache until `expires_at`.
    """

    __tablename__ = "saved_frame"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    # The position the owner chose, and the time of the picture that was on screen then.
    at_ms: Mapped[int] = mapped_column(BigInteger)
    frame_ms: Mapped[int | None] = mapped_column(BigInteger)
    kept: Mapped[bool]
    # The one row that stands for the picture at `frame_ms`. Only set once that is known and no other row
    # does: a press at another moment within the same picture then finds this one.
    holds_picture: Mapped[bool] = mapped_column(default=False)
    state: Mapped[AssetState] = mapped_column(Text, default="pending")
    job_id: Mapped[UUID | None]
    relative_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    # As in `DerivedAsset`.
    made_from: Mapped[Json | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    expires_at: Mapped[datetime | None]
    # Removed by the owner, who can undo it: the file stays.
    deleted_at: Mapped[datetime | None]
    # The activity event of that removal, which an undo refers to.
    removed_event_id: Mapped[UUID | None]

    __table_args__ = (
        one_of("state", AssetState),
        # A second click saves nothing twice.
        Index(
            "uq_saved_frame_position",
            "content_id",
            "at_ms",
            "kept",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_saved_frame_picture",
            "content_id",
            "frame_ms",
            "kept",
            unique=True,
            postgresql_where=text("holds_picture AND deleted_at IS NULL"),
        ),
    )


class MomentPicture(Base):
    """The picture of a bookmark, about 640 px wide, in the `saved` store.

    Part of the backup: a video that is gone cannot give it again. Never listed as a picture of the owner.
    """

    __tablename__ = "moment_picture"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    at_ms: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[AssetState] = mapped_column(Text, default="pending")
    job_id: Mapped[UUID | None]
    relative_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    # As in `DerivedAsset`.
    made_from: Mapped[Json | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("state", AssetState), UniqueConstraint("content_id", "at_ms"))
