"""What the routes of games share."""

from typing import Annotated

from fastapi import Query

from runback.games import decisions
from runback.games.schemas import SavedOut

Words = Annotated[str | None, Query(max_length=200)]


Year = Annotated[int | None, Query(ge=1900, le=2200)]


def saved_out(saved: decisions.Saved) -> SavedOut:
    return SavedOut(
        event_id=saved.event_id,
        game_id=saved.game_id,
        correction_ids=saved.rule_ids,
        changed_files=saved.changed_files,
        conflicting_recordings=saved.conflicting_recordings,
        left_playthroughs=saved.left_playthroughs,
    )
