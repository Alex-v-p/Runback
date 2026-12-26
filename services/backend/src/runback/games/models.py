"""Library meaning: games, playthroughs, recordings and how files belong to them."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    REAL,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from runback.core import clock
from runback.core.db import Base, Json
from runback.core.enums import Answer, Origin, ReviewState, one_of
from runback.core.ids import new_id

RuleScope = Literal["folder", "pattern", "recording", "entry"]
DatePrecision = Literal["year", "month", "day", "minute", "second"]
DateOrigin = Literal["owner", "file_name", "year_folder"]
RenditionRole = Literal["original", "copy", "excerpt", "unknown"]
Alignment = Literal["unverified", "verified", "rejected"]
LinkState = Literal["suggested", "accepted"]
CopyRelation = Literal["same_timeline", "excerpt", "part"]
NameMatch = Literal["starts_with", "contains"]
# Two answers without a game: it is none, or the owner does not know which.
NoGame = Literal["not_a_game", "not_known"]
AliasKind = Literal["recognised", "joined", "confirmed", "added", "earlier_name"]
OrderMode = Literal["by_time", "by_hand"]
ClosedReason = Literal["ungrouped", "joined", "moved", "taken_out", "other_game", "refused", "undone"]
LinkReason = Literal["same_folder", "folder_above", "same_day", "playthrough_folder"]
QuestionState = Literal["open", "later", "answered", "gone"]


class Game(Base):
    __tablename__ = "game"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(Text)
    title_key: Mapped[str] = mapped_column(Text, index=True)
    origin: Mapped[Origin] = mapped_column(Text)
    merged_into_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)
    # When the owner chose the title. Such a title never follows a folder.
    title_set_at: Mapped[datetime | None]
    # The picture of a video at a second, or an image. "owner": chosen by hand.
    cover_content_id: Mapped[UUID | None] = mapped_column(ForeignKey("content.id"), index=True)
    cover_at_ms: Mapped[int | None] = mapped_column(BigInteger)
    cover_origin: Mapped[Origin | None] = mapped_column(Text)
    # Goes up when the owner changes a name, an order or the members of its playthroughs, and never
    # because of new files or suggestions.
    playthroughs_version: Mapped[int] = mapped_column(default=1)
    # Set when the creation of this game was undone. The row stays: corrections may refer to it.
    removed_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("origin", Origin),
        one_of("cover_origin", Origin),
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
    # How it became a name of this game. NULL: from before this was kept.
    kind: Mapped[AliasKind | None] = mapped_column(Text)
    set_at: Mapped[datetime | None]
    # Leads to this game in Search only, because folders with this name belong to another game.
    search_only: Mapped[bool] = mapped_column(default=False)

    __table_args__ = (one_of("origin", Origin), one_of("state", ReviewState), one_of("kind", AliasKind))


class GamesApart(Base):
    """Two games of which the owner said that they are different, however alike their names are."""

    __tablename__ = "games_apart"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    game_id: Mapped[UUID] = mapped_column(ForeignKey("game.id"), index=True)
    other_game_id: Mapped[UUID] = mapped_column(ForeignKey("game.id"), index=True)
    decided_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (CheckConstraint("game_id <> other_game_id", name="two_games"),)


Index(
    "uq_games_apart_pair",
    func.least(GamesApart.game_id, GamesApart.other_game_id),
    func.greatest(GamesApart.game_id, GamesApart.other_game_id),
    unique=True,
)


class PlaythroughListSeen(Base):
    """When the owner last opened the recordings of a game without a playthrough. Newer ones are "New"."""

    __tablename__ = "playthrough_list_seen"

    game_id: Mapped[UUID] = mapped_column(ForeignKey("game.id"), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(default=clock.now)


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
    # Why it was suggested, with all its folders: `{"reason": ..., "folder_entry_ids": [...]}`.
    suggestion: Mapped[Json | None]
    # "by_hand": the owner chose the order, so `recording.position` counts.
    order_mode: Mapped[OrderMode] = mapped_column(Text, default="by_time")
    # The owner said that this is no playthrough. It is never suggested again, also not after ungrouping.
    refused_at: Mapped[datetime | None]
    # Out of use. The row stays, so the folder does not suggest it again and an old link can say why.
    removed_at: Mapped[datetime | None]
    # Why. NULL while it is in use, and for one from before this was kept.
    closed_reason: Mapped[ClosedReason | None] = mapped_column(Text)
    # Where an old link leads after a join.
    forwards_to_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    # Goes up with every save of the owner, so that a page with an older one is refused.
    version: Mapped[int] = mapped_column(default=1)

    __table_args__ = (
        one_of("origin", Origin),
        one_of("order_mode", OrderMode),
        one_of("closed_reason", ClosedReason),
    )


class PlaythroughTie(Base):
    """The owner's answer to "Which came first?", for two recordings whose dates do not tell."""

    __tablename__ = "playthrough_tie"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    playthrough_id: Mapped[UUID] = mapped_column(ForeignKey("playthrough.id"), index=True)
    first_recording_id: Mapped[UUID] = mapped_column(ForeignKey("recording.id"), index=True)
    second_recording_id: Mapped[UUID] = mapped_column(ForeignKey("recording.id"), index=True)
    answered_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (CheckConstraint("first_recording_id <> second_recording_id", name="two_recordings"),)


Index(
    "uq_playthrough_tie_pair",
    PlaythroughTie.playthrough_id,
    func.least(PlaythroughTie.first_recording_id, PlaythroughTie.second_recording_id),
    func.greatest(PlaythroughTie.first_recording_id, PlaythroughTie.second_recording_id),
    unique=True,
)


class Recording(Base):
    """One logical session of play. Not called "session", to avoid confusion with signing in."""

    __tablename__ = "recording"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    game_origin: Mapped[Origin | None] = mapped_column(Text)
    # Why it has this game, or none: `RecordingEvidence` in games/refresh.py.
    game_evidence: Mapped[Json | None]
    # Which of the two, when the owner answered without a game.
    no_game: Mapped[NoGame | None] = mapped_column(Text)
    playthrough_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    # "owner" also with a NULL playthrough_id: taken out of one, so grouping must not put it back.
    playthrough_origin: Mapped[Origin | None] = mapped_column(Text)
    # A suggestion, apart from the grouping above: the owner says yes or no to it. After a no it stays here,
    # so that it is not suggested again.
    suggested_playthrough_id: Mapped[UUID | None] = mapped_column(ForeignKey("playthrough.id"), index=True)
    suggested_reason: Mapped[str | None] = mapped_column(Text)
    suggestion_refused_at: Mapped[datetime | None]
    title: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int | None]
    # The owner put it at that place, which only an undated recording needs. Otherwise the place was given
    # by numbering the whole list.
    place_by_owner: Mapped[bool] = mapped_column(default=False)
    # The local date and time as written in the evidence. No time zone, and never converted to UTC.
    recorded_local: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    recorded_precision: Mapped[DatePrecision | None] = mapped_column(Text)
    recorded_origin: Mapped[DateOrigin | None] = mapped_column(Text)
    date_evidence: Mapped[Json | None]
    # Only with a date of the owner, an unknown one included.
    date_answer: Mapped[Answer | None] = mapped_column(Text)
    date_answered_at: Mapped[datetime | None]
    origin: Mapped[Origin] = mapped_column(Text)
    merged_into_id: Mapped[UUID | None] = mapped_column(ForeignKey("recording.id"), index=True)
    # When the owner confirmed or dismissed it in the list of new recordings.
    reviewed_at: Mapped[datetime | None]
    # Set once 10 seconds were really played, and never cleared: not by finishing it, by starting again or
    # by removing the place. A limit on spoilers relies on it.
    ever_started: Mapped[bool] = mapped_column(default=False)
    # Set once it was watched to its end, and never cleared either. The end of an excerpt does not count for
    # the whole recording, only for the one that was made for that file.
    ever_finished: Mapped[bool] = mapped_column(default=False)
    # Taken off "Pick up where you left off", also when there is no place in it.
    taken_off_list_at: Mapped[datetime | None]
    # The version, sound track and subtitles that the owner chose last.
    play_choices: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    updated_at: Mapped[datetime] = mapped_column(default=clock.now, onupdate=clock.now)

    __table_args__ = (
        one_of("game_origin", Origin),
        one_of("playthrough_origin", Origin),
        one_of("recorded_precision", DatePrecision),
        one_of("recorded_origin", DateOrigin),
        one_of("date_answer", Answer),
        one_of("no_game", NoGame),
        one_of("origin", Origin),
    )


class RefusedGame(Base):
    """A game that the owner said a recording is not. Asked again only when its contents change."""

    __tablename__ = "refused_game"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    recording_id: Mapped[UUID] = mapped_column(ForeignKey("recording.id"))
    # NULL when there was no game with this title.
    game_id: Mapped[UUID | None] = mapped_column(ForeignKey("game.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    # Compared with the title of a game that is made later, so that the refusal holds for that one too.
    title_key: Mapped[str] = mapped_column(Text)
    refused_at: Mapped[datetime] = mapped_column(default=clock.now)

    __table_args__ = (UniqueConstraint("recording_id", "title_key"),)


class GameRule(Base):
    """An owner correction. `game_id` NULL means what `no_game` says.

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
    no_game: Mapped[NoGame | None] = mapped_column(Text)
    # "confirmed": the owner accepted the suggestion, so it does not stand in the list of rules.
    answer: Mapped[Answer] = mapped_column(Text, default="chosen")
    # How `pattern` is compared. NULL: as before, where `*` and `?` stand for other characters.
    match: Mapped[NameMatch | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    # A changed rule stays the same rule, so that it has one history.
    changed_at: Mapped[datetime] = mapped_column(default=clock.now)
    version: Mapped[int] = mapped_column(default=1)
    revoked_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("scope", RuleScope),
        one_of("no_game", NoGame),
        one_of("answer", Answer),
        one_of("match", NameMatch),
    )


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
    # For a session in several files: the time between the end of the part before and this one.
    break_before_ms: Mapped[int | None] = mapped_column(BigInteger)
    # The owner keeps it as the same recording although the pictures differ.
    same_anyway_at: Mapped[datetime | None]
    # How long this file was really played, all times together. That of a recording is the sum over its files,
    # which stays right when files are joined or taken apart. Only ever added to, in SQL.
    played_ms: Mapped[int] = mapped_column(BigInteger, default=0)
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
    # What the owner said it is, which can differ from what was suggested.
    answer_relation: Mapped[CopyRelation | None] = mapped_column(Text)
    state: Mapped[ReviewState] = mapped_column(Text, default="suggested")
    confidence: Mapped[float | None] = mapped_column(REAL)
    evidence: Mapped[Json | None]
    decided_at: Mapped[datetime | None]
    # Of the pictures compared before asking. All NULL: not compared yet.
    pictures_same: Mapped[int | None]
    pictures_different: Mapped[int | None]
    pictures_unclear: Mapped[int | None]
    # Where a short piece begins in the longer file (`content_id`). NULL: not looked up, or not found.
    piece_starts_at_ms: Mapped[int | None] = mapped_column(BigInteger)
    # What accepting it changed, to take the copy apart again: `MergeRecord` in games/pairs.py. NULL when
    # both files were one recording already. Only meaningful while the pair is accepted.
    merged: Mapped[Json | None]

    __table_args__ = (
        one_of("relation", CopyRelation),
        one_of("answer_relation", CopyRelation),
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
    reason_code: Mapped[LinkReason | None] = mapped_column(Text)
    # The day that both share, and whether that of the recording is only probable.
    reason_day: Mapped[date | None] = mapped_column(Date)
    is_day_probable: Mapped[bool | None]

    __table_args__ = (
        one_of("origin", Origin),
        one_of("state", ReviewState),
        one_of("reason_code", LinkReason),
    )


class DismissedSuggestion(Base):
    """A question the owner does not want to see again: "not now", or "not this game".

    The key names the kind of question and its subject; see games/checkup.py and games/refresh.py.
    """

    __tablename__ = "dismissed_suggestion"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    dismissed_at: Mapped[datetime] = mapped_column(default=clock.now)


class Question(Base):
    """A question for the owner with a number that stays, so that a link to it works after the answer."""

    __tablename__ = "question"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    # Which list it belongs to. Without a CHECK: every slice brings its own kinds.
    kind: Mapped[str] = mapped_column(Text)
    # Names the kind and the subject. Only one question with this key is open or put off.
    subject_key: Mapped[str] = mapped_column(Text)
    state: Mapped[QuestionState] = mapped_column(Text, default="open")
    # What the page shows with it, such as the clue.
    detail: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=clock.now)
    put_off_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    # Why it is gone without an answer, as a code.
    closed_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        one_of("state", QuestionState),
        Index(
            "uq_question_open_subject",
            "subject_key",
            unique=True,
            postgresql_where=text("state IN ('open', 'later')"),
        ),
        Index(None, "state", "kind", "created_at"),
    )


class QuestionItem(Base):
    """One of the things a question is about. A file that is unticked gets a question of its own."""

    __tablename__ = "question_item"

    question_id: Mapped[UUID] = mapped_column(ForeignKey("question.id"), primary_key=True)
    # The name of a table, such as "entry", and the id there.
    subject_type: Mapped[str] = mapped_column(Text, primary_key=True)
    subject_id: Mapped[UUID] = mapped_column(primary_key=True)
    # From 1, for a question that is answered in parts of 500.
    part_number: Mapped[int | None]
    position: Mapped[int] = mapped_column(default=0)

    __table_args__ = (Index(None, "subject_type", "subject_id"),)
