"""Library meaning: games, playthroughs, recordings and how files belong to them."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import REAL, BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import Origin, ReviewState, one_of
from runback.core.ids import new_id

RuleScope = Literal["folder", "pattern", "recording", "entry"]
DatePrecision = Literal["year", "month", "day", "minute", "second"]
DateOrigin = Literal["owner", "file_name", "year_folder"]
RenditionRole = Literal["original", "copy", "excerpt", "unknown"]
Alignment = Literal["unverified", "verified", "rejected"]
LinkState = Literal["suggested", "accepted"]
CopyRelation = Literal["same_timeline", "excerpt", "part"]


class Game(Base):
    __tablename__ = "game"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(Text)
    title_key: Mapped[str] = mapped_column(Text, index=True)
    origin: Mapped[Origin] = mapped_column(Text)
    merged_into_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # Set when the creation of this game was undone. The row stays: corrections may refer to it.
    removed_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("origin", Origin),
        Index(
            "ix_game_title_key_trigram",
            "title_key",
            postgresql_using="gin",
            postgresql_ops={"title_key": "gin_trgm_ops"},
        ),
    )


class GameAlias(Base):
    __tablename__ = "game_alias"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    game_id: Mapped[UUID] = mapped_column(ForeignKey("game.id"), index=True)
    alias: Mapped[str] = mapped_column(Text)
    alias_key: Mapped[str] = mapped_column(Text, index=True)
    origin: Mapped[Origin] = mapped_column(Text)
    state: Mapped[ReviewState] = mapped_column(Text)
    evidence: Mapped[Json | None]

    __table_args__ = (one_of("origin", Origin), one_of("state", ReviewState))


class Playthrough(Base):
    __tablename__ = "playthrough"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    game_id: Mapped[UUID] = mapped_column(ForeignKey("game.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(default=0)
    origin: Mapped[Origin] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # The folder it was suggested from. New recordings in that folder are suggested for it.
    folder_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    # Taken apart by the owner. The row stays, so the folder does not suggest it again.
    removed_at: Mapped[datetime | None]

    __table_args__ = (one_of("origin", Origin),)


class Recording(Base):
    """One logical session of play. Not called "session", to avoid confusion with signing in."""

    __tablename__ = "recording"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    game_origin: Mapped[Origin | None] = mapped_column(Text)
    # Why it has this game, or none: `RecordingEvidence` in games/refresh.py.
    game_evidence: Mapped[Json | None]
    playthrough_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    # "owner" also with a NULL playthrough_id: taken out of one, so grouping must not put it back.
    playthrough_origin: Mapped[Origin | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int | None]
    # The local date and time as written in the evidence. No time zone, and never converted to UTC.
    recorded_local: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    recorded_precision: Mapped[DatePrecision | None] = mapped_column(Text)
    recorded_origin: Mapped[DateOrigin | None] = mapped_column(Text)
    date_evidence: Mapped[Json | None]
    origin: Mapped[Origin] = mapped_column(Text)
    merged_into_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    # When the owner confirmed or dismissed it in the list of new recordings.
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)

    __table_args__ = (
        one_of("game_origin", Origin),
        one_of("playthrough_origin", Origin),
        one_of("recorded_precision", DatePrecision),
        one_of("recorded_origin", DateOrigin),
        one_of("origin", Origin),
    )


class GameRule(Base):
    """An owner correction. `game_id` NULL means "not a game, or unknown".

    The `folder` scope points at the entry of a directory and covers everything below it.
    """

    __tablename__ = "game_rule"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    scope: Mapped[RuleScope] = mapped_column(Text)
    source_id: Mapped[UUID | None] = mapped_column(ForeignKey("source.id"), index=True)
    pattern: Mapped[str | None] = mapped_column(Text)
    recording_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("entry.id"), index=True)
    # For the `entry` scope: the bytes the owner judged. Other bytes at this path are another video.
    content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    revoked_at: Mapped[datetime | None]

    __table_args__ = (one_of("scope", RuleScope),)


class GameAssignment(Base):
    """The recomputable result per entry. Owner rules always win over suggestions."""

    __tablename__ = "game_assignment"

    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"), primary_key=True)
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    origin: Mapped[Origin] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(REAL)
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[Json | None]
    rule_id: Mapped[UUID | None] = mapped_column(ForeignKey("game_rule.id"), index=True)
    computed_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (one_of("origin", Origin),)


class Rendition(Base):
    """A file content that shows (part of) a recording.

    A position in this content plus `offset_ms` is the position in the recording. The timeline of the
    recording is that of its original, whose own offset is 0. Until `alignment` is `verified`, the
    offset is unknown and no position may be shared with the other renditions.
    """

    __tablename__ = "rendition"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    recording_id: Mapped[UUID] = mapped_column(ForeignKey("recording.id"), index=True)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), unique=True)
    # The recording made for this content, while an accepted copy shows it under another one.
    home_recording_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    role: Mapped[RenditionRole] = mapped_column(Text, default="unknown")
    part_index: Mapped[int] = mapped_column(default=0)
    offset_ms: Mapped[int | None] = mapped_column(BigInteger)
    alignment: Mapped[Alignment] = mapped_column(Text, default="unverified")
    link_state: Mapped[LinkState] = mapped_column(Text, default="suggested")
    evidence: Mapped[Json | None]

    __table_args__ = (
        one_of("role", RenditionRole),
        one_of("alignment", Alignment),
        one_of("link_state", LinkState),
    )


class CopyCandidate(Base):
    __tablename__ = "copy_candidate"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    other_content_id: Mapped[UUID] = mapped_column(ForeignKey("content.id"), index=True)
    relation: Mapped[CopyRelation] = mapped_column(Text)
    state: Mapped[ReviewState] = mapped_column(Text, default="suggested")
    confidence: Mapped[float | None] = mapped_column(REAL)
    evidence: Mapped[Json | None]
    decided_at: Mapped[datetime | None]
    # What accepting it changed, to take the copy apart again: `MergeRecord` in games/pairs.py. NULL when
    # both files were one recording already. Only meaningful while the pair is accepted.
    merged: Mapped[Json | None]

    __table_args__ = (
        one_of("relation", CopyRelation),
        one_of("state", ReviewState),
        CheckConstraint("content_id <> other_content_id", name="two_contents"),
    )


# Once in either order, whatever the relation, so a pair the owner decided is not suggested again.
Index(
    "uq_copy_candidate_pair",
    func.least(CopyCandidate.content_id, CopyCandidate.other_content_id),
    func.greatest(CopyCandidate.content_id, CopyCandidate.other_content_id),
    unique=True,
)


class CompanionLink(Base):
    """An image, PDF or other file that belongs with a game, playthrough or recording."""

    __tablename__ = "companion_link"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey("entry.id"), index=True)
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    playthrough_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    recording_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    origin: Mapped[Origin] = mapped_column(Text)
    state: Mapped[ReviewState] = mapped_column(Text)
    evidence: Mapped[Json | None]

    __table_args__ = (one_of("origin", Origin), one_of("state", ReviewState))


class DismissedSuggestion(Base):
    """A question the owner does not want to see again: "not now", or "not this game".

    The key names the kind of question and its subject; see games/checkup.py and games/refresh.py.
    """

    __tablename__ = "dismissed_suggestion"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    dismissed_at: Mapped[datetime] = mapped_column(default=clock.now)
