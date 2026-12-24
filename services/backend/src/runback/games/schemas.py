"""Records that several parts of the games API share."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from runback.core.enums import MediaKind, Origin
from runback.games.dates import ClueSource, DateState
from runback.games.models import (
    Alignment,
    DateOrigin,
    DatePrecision,
    RenditionRole,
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


class DecisionIn(BaseModel):
    accept: bool
