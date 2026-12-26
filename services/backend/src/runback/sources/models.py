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
# What the database allows. Nothing uses the last three yet; the slice that does adds them to `ScanState`,
# which is part of the API. "waiting": it did not answer, and is tried again at `next_try_at`. "held": too
# much of a year is gone. What is new in it waits as well, until the end of the check tells whether the
# files moved.
StoredScanState = Literal[
    "running",
    "complete",
    "incomplete",
    "needs_confirmation",
    "failed",
    "cancelled",
    "queued",
    "waiting",
    "held",
]
CheckState = Literal["running", "complete", "stopped", "failed"]
EntryKind = Literal["directory", "file"]
Presence = Literal["present", "missing"]
Access = Literal["ok", "denied", "excluded", "unreadable"]
Stability = Literal["stable", "growing"]
FingerprintKind = Literal["full", "sampled"]
LocationReason = Literal["first_seen", "replaced", "moved"]
# What a check last found at the path of a file, about the bytes that it held. "other_file": another file has
# its name. Damage is apart, because a damaged file is there: see `DamageCheck`.
FoundState = Literal["there", "gone", "other_file", "away", "not_allowed"]
# "whole": every byte that can show damage was read. "ends": every other check, such as the start and the end
# of a video, the first of several frames of a picture, and any check of a PDF.
DamageCheckKind = Literal["ends", "whole"]
MatchReason = Literal["possible_duplicate", "possible_move"]
# What the first bytes of a file say it is, whatever its name.
FoundKind = Literal["video", "image", "pdf", "svg", "html", "other"]
VersionDecision = Literal["left", "carried_over"]
# The lists in Settings and Check-up from which the owner can take a file.
FileList = Literal["missing", "needs_a_look", "failed_work"]
WaitingKind = Literal["accept", "refuse", "confirm_year", "undo"]
WaitingState = Literal["waiting", "carried_out", "dropped", "taken_back"]


class Source(Base):
    __tablename__ = "source"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    # Stands in addresses. Made once from the first name, and never changed by a rename.
    key: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    # Relative to RUNBACK_SOURCES_ROOT, so the mount can move without touching the database.
    root_path: Mapped[str] = mapped_column(Text, unique=True)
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
    # When the last complete check of it began and ended. NULL: never, or for the beginning not known.
    last_complete_scan_started_at: Mapped[datetime | None]
    last_complete_scan_at: Mapped[datetime | None]
    # `Installation.restores` when that check began. Another number now: not certain since a backup was put
    # back.
    last_complete_scan_restores: Mapped[int] = mapped_column(default=0)
    generation: Mapped[int] = mapped_column(default=0)
    # The owner confirmed that it is empty. Cleared when a file is found, and by undo.
    emptied_confirmed_at: Mapped[datetime | None]
    # A year the owner does not want in Runback, also before its folder was ever read.
    left_out_at: Mapped[datetime | None]
    # The same folder, seen through another source. That one is read, this one only while it is away.
    same_as_id: Mapped[UUID | None] = mapped_column(ForeignKey("dataset.id"), index=True)

    __table_args__ = (one_of("health", Health), UniqueConstraint("source_id", "relative_path"))


class ScanCheck(Base):
    """One check, of the whole library or a part of it, with a `ScanRun` for each dataset it looks at."""

    __tablename__ = "scan_check"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    # Not a foreign key: old jobs may be cleaned up.
    job_id: Mapped[UUID | None]
    state: Mapped[CheckState] = mapped_column(Text, default="running")
    started_at: Mapped[datetime] = mapped_column(default=clock.now)
    finished_at: Mapped[datetime | None]
    # "Check the rest": the check that stopped, of which this one is the second part.
    continues_id: Mapped[UUID | None] = mapped_column(ForeignKey("scan_check.id"), index=True)

    __table_args__ = (one_of("state", CheckState),)


class ScanCheckSource(Base):
    """A source within a check. It can be paused or stopped while the check goes on with the others."""

    __tablename__ = "scan_check_source"

    check_id: Mapped[UUID] = mapped_column(ForeignKey("scan_check.id"), primary_key=True)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("source.id"), primary_key=True, index=True)
    position: Mapped[int] = mapped_column(default=0)
    paused_at: Mapped[datetime | None]
    stopped_at: Mapped[datetime | None]


class ScanRun(Base):
    __tablename__ = "scan_run"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("dataset.id"))
    check_id: Mapped[UUID | None] = mapped_column(ForeignKey("scan_check.id"), index=True)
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
    # The folder that is being read, relative to the source.
    current_folder: Mapped[str | None] = mapped_column(Text)
    tries: Mapped[int] = mapped_column(default=0)
    next_try_at: Mapped[datetime | None]
    detail: Mapped[Json | None]

    __table_args__ = (one_of("state", StoredScanState), Index(None, "dataset_id", "started_at"))


class ScanFolder(Base):
    """A folder that a scan read, so that a check that stopped can go on with the others."""

    __tablename__ = "scan_folder"

    scan_run_id: Mapped[UUID] = mapped_column(ForeignKey("scan_run.id"), primary_key=True)
    relative_path: Mapped[str] = mapped_column(Text, primary_key=True)
    read_at: Mapped[datetime] = mapped_column(default=clock.now)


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
    # NULL: nobody looked yet.
    found_kind: Mapped[FoundKind | None] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(Text)
    fingerprint_kind: Mapped[FingerprintKind] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (
        one_of("media_kind", MediaKind),
        one_of("found_kind", FoundKind),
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
    # The history entry of that decision. Undoing it refers to this one.
    decision_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)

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
    # The history entry of the check that found it. There is no entry of its own for a new file.
    first_seen_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(default=clock.now)
    last_seen_generation: Mapped[int]
    missing_since: Mapped[datetime | None]
    # Hidden by the owner; survives rescans and moves.
    hidden_at: Mapped[datetime | None]
    # A folder the owner does not want in Runback, apart from `access` "excluded". An inner folder keeps
    # its own mark when one above it is included again.
    left_out_at: Mapped[datetime | None]
    # For a folder: when it was last listed completely, with everything below it.
    listed_at: Mapped[datetime | None]
    # The same folder, seen through another source: as `Dataset.same_as_id`.
    same_as_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    # New in a year of which the confirmation was undone: out of sight, with the owner's work, until the
    # question about that year is answered again.
    set_aside_at: Mapped[datetime | None]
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
        # Folders whose condition also holds for everything below them. Few are, and every file asks.
        Index(
            "ix_entry_marked_folder",
            "source_id",
            "relative_path",
            postgresql_where=text("kind = 'directory' AND (left_out_at IS NOT NULL OR access <> 'ok')"),
        ),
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
    # Stays as it was when the source is no longer used or the year is left out. "gone" and "other_file" only
    # change when a check sees these bytes there again, so a place that goes away does not hide them. A whole
    # year or source that is away is not written here, only in its health. NULL: not known.
    last_found: Mapped[FoundState | None] = mapped_column(Text)

    __table_args__ = (
        one_of("reason", LocationReason),
        one_of("last_found", FoundState),
        Index(None, "entry_id", "valid_from"),
    )


class DamageCheck(Base):
    """The last check for damage of one file, of each kind. Without a row: none that is known.

    Per file and not per content, because the same bytes in another folder are only certain once that file
    was read itself. Written when a check ends, so one that stopped halfway leaves the earlier one.
    """

    __tablename__ = "damage_check"

    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"), primary_key=True)
    # The bytes it held then.
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), primary_key=True, index=True)
    kind: Mapped[DamageCheckKind] = mapped_column(Text, primary_key=True)
    # When its first part was read, also when it went on after a stop.
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    # `Installation.restores` at that beginning. No default: a check that forgets it must fail.
    restores: Mapped[int]
    # Where the damage is: `media.models.ReadableRange`.
    found_damage: Mapped[bool]

    __table_args__ = (one_of("kind", DamageCheckKind),)


class NewFile(Base):
    """A file that turned up after the first complete check of its year. Without a row it is not new.

    Per content, because other bytes at the same path are another file to judge.
    """

    __tablename__ = "new_file"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"))
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    # Equal for all files of one check.
    became_new_at: Mapped[datetime] = mapped_column(default=clock.now, index=True)
    answered_at: Mapped[datetime | None]
    put_off_at: Mapped[datetime | None]

    __table_args__ = (UniqueConstraint("entry_id", "content_id"),)


class FormerPath(Base):
    """Where a folder was before it was renamed or moved, so that old links still lead to it."""

    __tablename__ = "former_path"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"), index=True)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("source.id"))
    relative_path: Mapped[str] = mapped_column(Text)
    until: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (Index(None, "source_id", "relative_path", "until"),)


class VersionAnswer(Base):
    """What the owner said about the marks on an earlier version of a file."""

    __tablename__ = "version_answer"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"))
    # The earlier version.
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    answer: Mapped[VersionDecision] = mapped_column(Text)
    answered_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("answer", VersionDecision), UniqueConstraint("entry_id", "content_id"))


class FileOffList(Base):
    """A file the owner took off a list. It returns with other bytes, or with another problem."""

    __tablename__ = "file_off_list"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"))
    list_name: Mapped[FileList] = mapped_column(Text)
    content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    # The code of the problem it had then.
    problem: Mapped[str | None] = mapped_column(Text)
    taken_off_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("list_name", FileList), UniqueConstraint("entry_id", "list_name"))


class WaitingAnswer(Base):
    """An answer or undo that the owner gave while a check ran. It is carried out when the check allows it,
    or dropped when the check finds something else than the owner saw.
    """

    __tablename__ = "waiting_answer"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    kind: Mapped[WaitingKind] = mapped_column(Text)
    question_id: Mapped[UUID | None] = mapped_column(ForeignKey("question.id"), index=True)
    # Of a question in parts of 500.
    part_number: Mapped[int | None]
    dataset_id: Mapped[UUID | None] = mapped_column(ForeignKey("dataset.id"), index=True)
    # The missing files and the numbers that the owner saw. Other ones drop the answer.
    seen: Mapped[Json | None]
    # Its line in the history, and for an undo the line that it undoes.
    first_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    undoes_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("activity_event.id"), index=True)
    state: Mapped[WaitingState] = mapped_column(Text, default="waiting")
    # Why it was dropped, as a code.
    end_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    ended_at: Mapped[datetime | None]

    __table_args__ = (one_of("kind", WaitingKind), one_of("state", WaitingState))
