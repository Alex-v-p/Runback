"""What the API returns for games and recordings, and accepts for the date and title of a recording."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from runback.core.enums import Origin
from runback.games.models import (
    DatePrecision,
)
from runback.games.schemas import RecordedTimeOut, RecordingItem, SourceRef
from runback.games.schemas_copies import CopySuggestionOut
from runback.games.schemas_playthroughs import CompanionOut
from runback.games.schemas_rules import AliasOut, CorrectionOut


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


class RecordingDetail(RecordingItem):
    copy_suggestions: list[CopySuggestionOut]
    companions: list[CompanionOut]
    corrections: list[CorrectionOut]


class RecordingDateIn(BaseModel):
    recorded_local: datetime | None = Field(description="Null: the owner leaves the date unknown.")
    recorded_precision: DatePrecision | None


class RecordingTitleIn(BaseModel):
    title: Annotated[str, Field(max_length=200)] | None
