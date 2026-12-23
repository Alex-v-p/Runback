"""What the games API returns and accepts."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from runback.core.enums import MediaKind, Origin, ReviewState
from runback.games.dates import ClueSource, DateState
from runback.games.models import (
    Alignment,
    CopyRelation,
    DateOrigin,
    DatePrecision,
    RenditionRole,
    RuleScope,
)
from runback.games.recognition import ClueKind
from runback.games.refresh import RecordingState

Title = Annotated[str, Field(min_length=1, max_length=200)]
Ids = Annotated[list[UUID], Field(min_length=1, max_length=500)]

# The same words as the lists of the library.
Availability = Literal[
    "available",
    "offline",
    "no_access",
    "excluded",
    "unreadable",
    "not_checked",
    "growing",
    "missing",
]

# ---------------------------------------------------------------- small shared records


class SourceRef(BaseModel):
    id: UUID
    name: str


class GameRef(BaseModel):
    id: UUID
    title: str


class PlaythroughRef(BaseModel):
    id: UUID
    title: str
    origin: Origin


class FileRef(BaseModel):
    """One location of a file."""

    entry_id: UUID
    content_id: UUID | None
    name: str
    path: str
    source: SourceRef
    year: int | None
    media_kind: MediaKind | None
    size_bytes: int | None
    modified_at: datetime | None = Field(description="A fact about the file, never a recording date.")
    availability: Availability
    hidden: bool


class RecordedTimeOut(BaseModel):
    total_ms: int
    maybe_twice_ms: int = Field(description="Part of the total that open copy questions may count twice.")
    hidden_ms: int = Field(description="Part of the total from files the owner hid.")
    recordings: int
    unknown_length: int = Field(description="Recordings that add nothing because their length is unknown.")


class GameCandidateOut(BaseModel):
    game_id: UUID | None = Field(description="Null when there is no game with this title yet.")
    title: str
    kind: ClueKind
    reason: str
    confidence: float


class GameOptionOut(BaseModel):
    game: GameRef | None
    origin: Origin
    reason: str
    entry_id: UUID


class GameLine(BaseModel):
    """The game of a recording and why. `conflict`: its files are under different games."""

    state: RecordingState
    game: GameRef | None
    origin: Origin | None = Field(description="`owner` without a game: the owner said it has none.")
    reason: str
    candidates: list[GameCandidateOut]
    options: list[GameOptionOut]


class DateClueOut(BaseModel):
    source: ClueSource
    value: datetime
    precision: DatePrecision
    text: str


class RecordingDate(BaseModel):
    """Local time as written, without a time zone. `conflict`: the clues disagree, so none is used."""

    recorded_local: datetime | None
    recorded_precision: DatePrecision | None
    recorded_origin: DateOrigin | None
    set_by_owner: bool
    state: DateState
    clues: list[DateClueOut]


class VersionOut(BaseModel):
    content_id: UUID
    role: RenditionRole
    is_original: bool
    alignment: Alignment
    offset_ms: int | None = Field(
        description="Add this to a position in this version to get the position in the recording."
    )
    alignment_reason: str | None
    checked_by: Literal["app", "owner"] | None
    duration_ms: int | None
    files: list[FileRef]


class RecordingItem(BaseModel):
    id: UUID
    title: str = Field(description="The owner's title, or else the name of the original file.")
    has_own_title: bool
    game: GameLine
    playthrough: PlaythroughRef | None
    position: int | None
    date: RecordingDate
    duration_ms: int | None
    versions: list[VersionOut]
    hidden: bool = Field(description="Every file of it is hidden by the owner.")
    is_new: bool
    possible_copies: int


# ---------------------------------------------------------------- games


class GameItem(BaseModel):
    id: UUID
    title: str
    origin: Origin
    years: list[int]
    sources: list[SourceRef]
    folders: int
    recordings: int
    images: int
    pdfs: int
    other_files: int
    away_files: int = Field(description="Files that cannot be opened now, such as on an offline source.")
    recorded_time: RecordedTimeOut
    possible_recordings: int = Field(description="Recordings that may belong here; the owner decides.")
    conflicts: int = Field(description="Recordings that are under this game and another one.")
    suggested_aliases: int
    cover_content_id: UUID | None


class NoGameSummary(BaseModel):
    recordings: int


class GameList(BaseModel):
    items: list[GameItem]
    without_game: NoGameSummary


class AliasOut(BaseModel):
    id: UUID
    alias: str
    origin: Origin
    state: ReviewState
    kind: str | None = Field(
        description="`same_name`: grouped already, refusing splits it. Others wait for the owner."
    )
    reason: str | None


class GameYear(BaseModel):
    """One year in one source. An offline or half-scanned year is not an empty year."""

    source: SourceRef
    year: int | None
    recordings: int
    files: int
    folders: int
    health: str
    last_complete_scan_at: datetime | None


class FolderRef(BaseModel):
    entry_id: UUID
    path: str
    source: SourceRef
    year: int | None
    reason: str
    origin: Origin


class GameDetail(GameItem):
    aliases: list[AliasOut]
    by_year: list[GameYear]
    game_folders: list[FolderRef]


class CompanionOut(BaseModel):
    id: UUID
    file: FileRef
    origin: Origin
    state: ReviewState
    reason: str | None
    target_type: Literal["game", "playthrough", "recording"]
    target_id: UUID
    target_title: str


class LinkCandidate(BaseModel):
    target_type: Literal["playthrough", "recording"]
    target_id: UUID
    title: str
    game_title: str | None
    path: str | None
    reason: str


# ---------------------------------------------------------------- playthroughs


class PlaythroughItem(BaseModel):
    id: UUID
    title: str
    origin: Origin
    position: int
    recorded_time: RecordedTimeOut
    first_local: datetime | None
    last_local: datetime | None


class Organisation(BaseModel):
    game: GameRef
    revision: str = Field(description="Send this back when saving, so nothing newer is overwritten.")
    playthroughs: list["OrganisedPlaythrough"]
    ungrouped: list[RecordingItem]
    copy_suggestions: list["CopySuggestionOut"]


class OrganisedPlaythrough(PlaythroughItem):
    recordings: list[RecordingItem]


class Gap(BaseModel):
    """Time between two recordings. Never part of the recorded time."""

    days: int
    ms: int | None = Field(description="Null when a time of day is not known.")


class PlaythroughStep(BaseModel):
    recording: RecordingItem
    gap_before: Gap | None


class PlaythroughDetail(PlaythroughItem):
    game: GameRef
    recordings: list[PlaythroughStep]
    undated: list[RecordingItem]
    companions: list[CompanionOut]


# ---------------------------------------------------------------- copies and check-up


class CopySuggestionOut(BaseModel):
    id: UUID
    relation: CopyRelation
    state: ReviewState
    confidence: float | None
    reason: str
    difference_ms: int | None
    several_originals: bool
    original_recording_id: UUID
    copy_recording_id: UUID
    original_content_id: UUID
    copy_content_id: UUID
    original_files: list[FileRef]
    copy_files: list[FileRef]
    # Both set and different: accepting needs a choice.
    original_playthrough: PlaythroughRef | None
    copy_playthrough: PlaythroughRef | None


class RecordingDetail(RecordingItem):
    copy_suggestions: list[CopySuggestionOut]
    companions: list[CompanionOut]
    corrections: list["CorrectionOut"]


CheckUpKind = Literal[
    "game_conflict",
    "copies_disagree",
    "possible_copy",
    "possible_excerpt",
    "unknown_game",
    "possible_alias",
    "uncertain_date",
    "correction_on_earlier_version",
    "correction_without_folder",
]


class CheckUpItem(BaseModel):
    """One open question. The filled fields depend on `kind`."""

    key: str = Field(description="Stable, and used to dismiss the question.")
    kind: CheckUpKind
    title: str
    reason: str
    dismissed: bool
    recording: RecordingItem | None = None
    copies: list[CopySuggestionOut] = Field(default=[], description="More than one: choose an original.")
    game: GameRef | None = None
    alias: AliasOut | None = None
    correction: "CorrectionOut | None" = None
    entry_id: UUID | None = None


class CheckUpPage(BaseModel):
    items: list[CheckUpItem]
    next_cursor: str | None
    counts: dict[CheckUpKind, int]
    dismissed: int


# ---------------------------------------------------------------- corrections


class CorrectionOut(BaseModel):
    id: UUID
    scope: RuleScope
    label: str
    game: GameRef | None
    pattern: str | None
    entry_id: UUID | None
    recording_id: UUID | None
    path: str | None
    source: SourceRef | None
    created_at: datetime
    applies: bool = Field(description="False when its folder or file is no longer found or has other bytes.")
    files: int = Field(description="Files that have their game because of this correction.")


class GameChoiceIn(BaseModel):
    """One of the three."""

    game_id: UUID | None = None
    new_title: Title | None = None
    not_a_game: bool = False

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.game_id is not None) + (self.new_title is not None) + self.not_a_game != 1:
            raise ValueError("give one of game_id, new_title and not_a_game")

        return self


class CorrectionIn(BaseModel):
    scope: RuleScope
    ids: Annotated[list[UUID], Field(max_length=500)] = Field(
        default=[],
        description="Files for `entry`, folders for `folder`, recordings for `recording`.",
    )
    pattern: Annotated[str, Field(max_length=200)] | None = Field(
        default=None,
        description="`*` and `?` match any text or character of the whole name; without them, a part of it.",
    )
    source_id: UUID | None = Field(default=None, description="Limits a pattern to one source.")
    game: GameChoiceIn

    @model_validator(mode="after")
    def _matching_target(self) -> Self:
        if (self.scope == "pattern") != (self.pattern is not None) or (self.scope == "pattern") == bool(
            self.ids
        ):
            raise ValueError("give a pattern for the scope pattern, and ids for any other scope")

        return self


class GameCount(BaseModel):
    game: GameRef | None
    files: int


class CorrectionPreviewOut(BaseModel):
    covered_files: int
    changed_files: int
    kept_files: int = Field(description="Files that keep their game because a closer correction wins.")
    current_games: list[GameCount]
    conflicting_recordings: int
    left_playthroughs: int
    sample: list[FileRef]


class SavedOut(BaseModel):
    """The history entry of the change, which can be undone, and what else it touched."""

    event_id: UUID
    game_id: UUID | None
    correction_ids: list[UUID]
    changed_files: int
    conflicting_recordings: list[UUID] = Field(
        description="Now without a game, because their files are under different ones."
    )
    left_playthroughs: list[UUID] = Field(
        description="Taken out of a playthrough because they now belong to another game."
    )


# ---------------------------------------------------------------- requests


class RenameIn(BaseModel):
    title: Title


class MergeIn(BaseModel):
    into_id: UUID


class AliasIn(BaseModel):
    alias: Title


class DecisionIn(BaseModel):
    accept: bool


class RefusalIn(BaseModel):
    game_id: UUID | None = None
    title: Title


class ReviewItemIn(BaseModel):
    recording_id: UUID
    game: GameChoiceIn | None = Field(
        default=None, description="Leave out to confirm the suggested game, or to dismiss one without."
    )


class ReviewIn(BaseModel):
    items: Annotated[list[ReviewItemIn], Field(min_length=1, max_length=500)]


class PlaythroughIn(BaseModel):
    id: UUID | None = Field(default=None, description="Leave out for a new one.")
    title: Title
    recording_ids: list[UUID] = Field(description="All its recordings, in order.")


class OrganisationIn(BaseModel):
    revision: str
    playthroughs: list[PlaythroughIn]
    removed_ids: list[UUID] = []
    ungrouped_ids: list[UUID] = []


class AddRecordingsIn(BaseModel):
    recording_ids: Ids
    move: bool = Field(default=False, description="Also take them out of another playthrough.")


class RecordingDateIn(BaseModel):
    recorded_local: datetime | None = Field(description="Null: the owner leaves the date unknown.")
    recorded_precision: DatePrecision | None


class RecordingTitleIn(BaseModel):
    title: Annotated[str, Field(max_length=200)] | None


class AcceptedPairIn(BaseModel):
    id: UUID
    playthrough_id: UUID | None = Field(default=None, description="The one to keep, when the files differ.")


class AcceptPairsIn(BaseModel):
    pairs: Annotated[list[AcceptedPairIn], Field(min_length=1, max_length=500)]


class IdsIn(BaseModel):
    ids: Ids


class AlignmentIn(BaseModel):
    offset_ms: Annotated[int, Field(ge=-86_400_000, le=86_400_000)]


class LinkIn(BaseModel):
    target_type: Literal["game", "playthrough", "recording"]
    target_id: UUID


class DismissIn(BaseModel):
    keys: Annotated[list[Annotated[str, Field(max_length=500)]], Field(min_length=1, max_length=500)]


class CarryOverIn(BaseModel):
    entry_id: UUID


class JobStarted(BaseModel):
    job_id: UUID
