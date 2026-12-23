"""What is known about a video, and the files made from it."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import one_of
from runback.core.ids import new_id

ProbeState = Literal["pending", "ok", "partial", "failed"]
RangeState = Literal["readable", "failed", "unverified"]
AssetKind = Literal["thumbnail", "seek_sheet", "preview", "page_image"]
AssetState = Literal["pending", "ready", "failed"]
AssetStore = Literal["derived", "cache"]


class MediaProbe(Base):
    __tablename__ = "media_probe"

    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True)
    state: Mapped[ProbeState] = mapped_column(Text, default="pending")
    container: Mapped[str | None] = mapped_column(Text)
    # An unknown duration is valid.
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    start_offset_ms: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    rotation: Mapped[int | None]
    frame_rate: Mapped[float | None]
    variable_frame_rate: Mapped[bool | None]
    video_codec: Mapped[str | None] = mapped_column(Text)
    audio_track_count: Mapped[int | None]
    streams: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    tags: Mapped[Json | None]
    tool_version: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    probed_at: Mapped[datetime | None]

    __table_args__ = (one_of("state", ProbeState),)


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
    __tablename__ = "derived_asset"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"))
    kind: Mapped[AssetKind] = mapped_column(Text)
    config_key: Mapped[str] = mapped_column(Text)
    state: Mapped[AssetState] = mapped_column(Text, default="pending")
    store: Mapped[AssetStore] = mapped_column(Text)
    # Relative to the store; empty until the file is ready.
    relative_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    detail: Mapped[Json | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    last_used_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("kind", AssetKind),
        one_of("state", AssetState),
        one_of("store", AssetStore),
        UniqueConstraint("content_id", "kind", "config_key"),
    )
