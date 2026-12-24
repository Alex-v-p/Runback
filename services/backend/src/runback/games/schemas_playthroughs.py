"""What the API returns and accepts for playthroughs and links from other files."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from runback.core.enums import Origin, ReviewState
from runback.games.schemas import FileRef, GameRef, Ids, RecordedTimeOut, RecordingItem, Title
from runback.games.schemas_copies import CopySuggestionOut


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


class LinkIn(BaseModel):
    target_type: Literal["game", "playthrough", "recording"]
    target_id: UUID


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
    copy_suggestions: list[CopySuggestionOut]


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
