"""Physical location: where files are, and which bytes they hold (`content`)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import MediaKind, ReviewState, one_of
from runback.core.ids import new_id

SourceOrigin = Literal["demo", "configured"]
Health = Literal["healthy", "degraded", "offline", "denied", "unverified", "unknown"]
ScanState = Literal["running", "complete", "incomplete", "needs_confirmation", "failed", "cancelled"]
EntryKind = Literal["directory", "file"]
Presence = Literal["present", "missing"]
Access = Literal["ok", "denied", "excluded", "unreadable"]
Stability = Literal["stable", "growing"]
FingerprintKind = Literal["full", "sampled"]
LocationReason = Literal["first_seen", "replaced", "moved"]
MatchReason = Literal["possible_duplicate", "possible_move"]


class Source(Base):
    __tablename__ = "source"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    key: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    # Relative to RUNBACK_SOURCES_ROOT, so the mount can move without touching the database.
    root_path: Mapped[str] = mapped_column(Text)
    origin: Mapped[SourceOrigin] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True)
    identity: Mapped[Json | None]
    health: Mapped[Health] = mapped_column(Text, default="unknown")
    health_detail: Mapped[str | None] = mapped_column(Text)
    health_checked_at: Mapped[datetime | None]
    last_complete_scan_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    # Removed from the app by the owner, who can undo it. Entries and owner edits stay.
    removed_at: Mapped[datetime | None]

    __table_args__ = (one_of("origin", SourceOrigin), one_of("health", Health))


class Dataset(Base):
    """A part of a source that can be offline on its own: a year folder, or '' for loose items."""

    __tablename__ = "dataset"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("source.id"))
    relative_path: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    year: Mapped[int | None]
    # File system facts at the last confirmed scan (device, type, top-level names). Only a hint that
    # another disk is mounted here; comparing the known entries decides.
    identity: Mapped[Json | None]
    health: Mapped[Health] = mapped_column(Text, default="unknown")
    health_detail: Mapped[str | None] = mapped_column(Text)
    health_checked_at: Mapped[datetime | None]
    last_seen_healthy_at: Mapped[datetime | None]
    last_complete_scan_at: Mapped[datetime | None]
    generation: Mapped[int] = mapped_column(default=0)

    __table_args__ = (one_of("health", Health), UniqueConstraint("source_id", "relative_path"))


class ScanRun(Base):
    __tablename__ = "scan_run"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("dataset.id"))
    generation: Mapped[int]
    state: Mapped[ScanState] = mapped_column(Text, default="running")
    trigger: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(default=clock.now)
    finished_at: Mapped[datetime | None]
    seen_directories: Mapped[int] = mapped_column(default=0)
    seen_files: Mapped[int] = mapped_column(default=0)
    added: Mapped[int] = mapped_column(default=0)
    changed: Mapped[int] = mapped_column(default=0)
    missing: Mapped[int] = mapped_column(default=0)
    moved: Mapped[int] = mapped_column(default=0)
    error_count: Mapped[int] = mapped_column(default=0)
    detail: Mapped[Json | None]

    __table_args__ = (one_of("state", ScanState), Index(None, "dataset_id", "started_at"))


class ScanError(Base):
    __tablename__ = "scan_error"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    scan_run_id: Mapped[UUID] = mapped_column(ForeignKey("scan_run.id"), index=True)
    relative_path: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)


class Content(Base):
    """Content identity: one row per distinct file content, however many places it is in."""

    __tablename__ = "content"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    media_kind: Mapped[MediaKind] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(Text)
    fingerprint_kind: Mapped[FingerprintKind] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (
        one_of("media_kind", MediaKind),
        one_of("fingerprint_kind", FingerprintKind),
        # Only a fingerprint of the whole file proves equal bytes. Files with the same sampled
        # fingerprint keep a row each, linked by a `ContentMatch`.
        Index(
            "uq_content_full_fingerprint",
            "size_bytes",
            "fingerprint",
            unique=True,
            postgresql_where=text("fingerprint_kind = 'full'"),
        ),
        Index(
            "ix_content_sampled_fingerprint",
            "size_bytes",
            "fingerprint",
            postgresql_where=text("fingerprint_kind = 'sampled'"),
        ),
    )


class ContentMatch(Base):
    """A pair that may be the same file, until a full comparison or the owner decides.

    A possible move also names its two entries: `entry_id` is the file that is gone or out of reach,
    `other_entry_id` the one that turned up. Their contents are the same row when the bytes were
    compared in full, and two rows when only samples were.
    """

    __tablename__ = "content_match"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    other_content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    other_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    reason: Mapped[MatchReason] = mapped_column(Text)
    state: Mapped[ReviewState] = mapped_column(Text, default="suggested")
    evidence: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    decided_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("reason", MatchReason),
        one_of("state", ReviewState),
        CheckConstraint(
            "content_id <> other_content_id OR COALESCE(entry_id <> other_entry_id, false)",
            name="two_files",
        ),
        # In either order, so a pair the owner rejected is not suggested again.
        Index(
            "uq_content_match_pair",
            "reason",
            text("LEAST(content_id, other_content_id)"),
            text("GREATEST(content_id, other_content_id)"),
            text("LEAST(entry_id, other_entry_id)"),
            text("GREATEST(entry_id, other_entry_id)"),
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )


class Entry(Base):
    """A file or folder at a path. The root folder of a source is one too, with path '' and depth 0.

    Never deleted by a scan, and never marked "offline" itself: readers derive availability from the
    health of the source and dataset plus `presence` (`sources.service.availability`).
    """

    __tablename__ = "entry"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("source.id"))
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("dataset.id"))
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"))
    kind: Mapped[EntryKind] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    relative_path: Mapped[str] = mapped_column(Text)
    # The exact bytes needed to open the file, when `relative_path` is an escaped form of them: some
    # part of the path, a parent folder included, is not valid UTF-8. Both come from `storable_path`.
    path_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    name_key: Mapped[str] = mapped_column(Text)
    # "C" collation: natural_sort_key relies on plain byte order.
    sort_key: Mapped[str] = mapped_column(Text(collation="C"))
    depth: Mapped[int]
    extension: Mapped[str | None] = mapped_column(Text)
    media_kind: Mapped[MediaKind | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # A filesystem fact, never by itself the date of the gameplay.
    modified_at: Mapped[datetime | None]
    file_identity: Mapped[Json | None]
    presence: Mapped[Presence] = mapped_column(Text, default="present")
    access: Mapped[Access] = mapped_column(Text, default="ok")
    stability: Mapped[Stability] = mapped_column(Text, default="stable")
    content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(default=clock.now)
    last_seen_at: Mapped[datetime] = mapped_column(default=clock.now)
    last_seen_generation: Mapped[int]
    missing_since: Mapped[datetime | None]
    # Hidden by the owner; survives rescans and moves.
    hidden_at: Mapped[datetime | None]
    # This record turned out to be a file that Runback already knew under another path. That entry took
    # over the path and the owner's work; this one stays as history and is left out of every list.
    joined_into_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)

    __table_args__ = (
        one_of("kind", EntryKind),
        one_of("media_kind", MediaKind),
        one_of("presence", Presence),
        one_of("access", Access),
        one_of("stability", Stability),
        # A missing entry keeps its last path as history, so a new file may take that path.
        Index(
            "uq_entry_present_path",
            "source_id",
            "relative_path",
            unique=True,
            postgresql_where=text("presence = 'present'"),
        ),
        Index(None, "source_id", "relative_path"),
        Index(None, "dataset_id", "last_seen_generation"),
        Index(None, "parent_id", "sort_key"),
        Index(
            "ix_entry_name_key_trigram",
            "name_key",
            postgresql_using="gin",
            postgresql_ops={"name_key": "gin_trgm_ops"},
        ),
    )


class EntryContent(Base):
    """Which content an entry held, and when. The open interval is the current one."""

    __tablename__ = "entry_content"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"))
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    valid_from: Mapped[datetime] = mapped_column(default=clock.now)
    valid_to: Mapped[datetime | None]
    reason: Mapped[LocationReason] = mapped_column(Text)

    __table_args__ = (one_of("reason", LocationReason), Index(None, "entry_id", "valid_from"))
