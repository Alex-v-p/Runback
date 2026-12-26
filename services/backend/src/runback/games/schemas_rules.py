"""What the API returns and accepts for corrections, names of games and the review of new recordings."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from runback.core.enums import Origin, ReviewState
from runback.games.models import (
    RuleScope,
)
from runback.games.schemas import FileRef, GameRef, SourceRef, Title


class AliasOut(BaseModel):
    id: UUID
    alias: str
    origin: Origin
    state: ReviewState
    kind: str | None = Field(
        description="`same_name`: grouped already, refusing splits it. Others wait for the owner."
    )
    reason: str | None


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


class RenameIn(BaseModel):
    title: Title


class MergeIn(BaseModel):
    into_id: UUID


class AliasIn(BaseModel):
    alias: Title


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


class CarryOverIn(BaseModel):
    entry_id: UUID
