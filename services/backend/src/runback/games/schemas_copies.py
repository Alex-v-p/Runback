"""What the API returns and accepts for copies and versions of a recording."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from runback.core.enums import ReviewState
from runback.games.models import (
    CopyRelation,
)
from runback.games.schemas import FileRef, Ids, PlaythroughRef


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


class AcceptedPairIn(BaseModel):
    id: UUID
    playthrough_id: UUID | None = Field(default=None, description="The one to keep, when the files differ.")


class AcceptPairsIn(BaseModel):
    pairs: Annotated[list[AcceptedPairIn], Field(min_length=1, max_length=500)]


class IdsIn(BaseModel):
    ids: Ids


class AlignmentIn(BaseModel):
    offset_ms: Annotated[int, Field(ge=-86_400_000, le=86_400_000)]


class JobStarted(BaseModel):
    job_id: UUID
