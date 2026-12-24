"""What the API returns and accepts for the check-up list."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from runback.games.schemas import GameRef, RecordingItem
from runback.games.schemas_copies import CopySuggestionOut
from runback.games.schemas_rules import AliasOut, CorrectionOut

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
    correction: CorrectionOut | None = None
    entry_id: UUID | None = None


class CheckUpPage(BaseModel):
    items: list[CheckUpItem]
    next_cursor: str | None
    counts: dict[CheckUpKind, int]
    dismissed: int


class DismissIn(BaseModel):
    keys: Annotated[list[Annotated[str, Field(max_length=500)]], Field(min_length=1, max_length=500)]
