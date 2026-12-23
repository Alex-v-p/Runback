"""What other features may use of games: hooks, shared totals, and resolving recordings."""

from collections.abc import Mapping
from datetime import timedelta
from importlib import import_module
from importlib.util import find_spec

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity.service import APP, record
from runback.games.changes import EVENT_SOURCE
from runback.games.companions import merged_recording_ids
from runback.games.decisions import resolve_recording
from runback.games.reading import playthrough_order
from runback.games.refresh import add_recordings, refresh_library
from runback.games.totals import (
    RecordedTime,
    recorded_time,
    recorded_time_by_game,
    recorded_time_by_playthrough,
)
from runback.games.undo import current_values, restore_values
from runback.jobs.contracts import JobContext
from runback.jobs.service import enqueue
from runback.sources.models import Content, Entry

__all__ = [
    "RecordedTime",
    "merged_recording_ids",
    "on_content_ready",
    "playthrough_order",
    "recorded_time",
    "recorded_time_by_game",
    "recorded_time_by_playthrough",
    "request_refresh",
    "resolve_recording",
]

REFRESH_JOB = "games.refresh"
# Catches what announces no new content: empty game folders, renames, and lengths that became known.
REFRESH_INTERVAL = timedelta(minutes=10)

UNDOABLE_ACTIONS = (
    "check_up.brought_back",
    "check_up.dismissed",
    "companion.accepted",
    "companion.linked",
    "companion.rejected",
    "companion.removed",
    "copy.accepted",
    "copy.alignment_confirmed",
    "copy.rejected",
    "copy.separated",
    "game.alias_accepted",
    "game.alias_added",
    "game.alias_rejected",
    "game.corrected",
    "game.correction_removed",
    "game.merged",
    "game.renamed",
    "game.suggestion_rejected",
    "playthrough.recordings_added",
    "playthroughs.organised",
    "recording.date_cleared",
    "recording.date_set",
    "recording.renamed",
    "recordings.reviewed",
)


class RefreshPayload(BaseModel):
    """The whole library, always: the result of one file depends on the others."""


def on_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Called when a stable file has a content identity. Safe to repeat."""
    if content.media_kind == "video":
        # At once, so that a new video can be opened before its game is known.
        add_recordings(db, [content.id])

    request_refresh(db)


def request_refresh(db: Session) -> None:
    """Works out games, copies, playthroughs and dates again. Call it last in the transaction.

    For any change to files or lengths that `on_content_ready` does not announce.
    """
    enqueue(db, REFRESH_JOB, RefreshPayload(), dedupe_key="library", requested_by=APP)


def run_refresh(context: JobContext, _payload: RefreshPayload) -> dict[str, object]:
    with context.db() as db:
        result = refresh_library(db)
        new_games = [game.title for game in result.new_games]

        # No event for a refresh that found nothing: it runs every few minutes.
        if new_games or result.new_copy_suggestions:
            record(
                db,
                actor=APP,
                action="library.recognised",
                target_type="library",
                summary=f"Found {len(new_games)} new games, {result.new_copy_suggestions} possible copies.",
                changes={"new_games": new_games[:100], "possible_copies": result.new_copy_suggestions},
                source=EVENT_SOURCE,
            )

    return {
        "new_games": len(new_games),
        "possible_copies": result.new_copy_suggestions,
        "changed_entries": len(result.entries),
    }


def refresh_targets(_db: Session) -> Mapping[str, BaseModel]:
    return {"library": RefreshPayload()}


def register_undo() -> None:
    """Offers undo for the actions above in the history.

    ASSUMPTION(B9): `activity.undo` is built at the same time as this package. Once it is merged, this
    becomes an ordinary import.
    """
    if find_spec("runback.activity.undo") is None:
        return

    undo = import_module("runback.activity.undo")

    for action in UNDOABLE_ACTIONS:
        undo.register(undo.UndoHandler(action, current=current_values, restore=restore_values))


register_undo()
