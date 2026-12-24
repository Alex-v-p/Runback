"""What other features may use of games: hooks, shared totals, and resolving recordings."""

from collections.abc import Mapping
from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy.orm import Session

from runback.activity import undo
from runback.activity.service import APP, record
from runback.core import clock
from runback.games.changes import EVENT_SOURCE
from runback.games.decisions import resolve_recording
from runback.games.link_targets import merged_recording_ids
from runback.games.reading import playthrough_order
from runback.games.refresh import add_recordings, refresh_library
from runback.games.totals import (
    RecordedTime,
    recorded_time,
    recorded_time_by_game,
    recorded_time_by_playthrough,
)
from runback.games.undo import current_values, gives_way, is_note, restore_values
from runback.jobs.contracts import JobContext
from runback.jobs.service import enqueue
from runback.sources.models import Content, Entry

__all__ = [
    "RecordedTime",
    "merged_recording_ids",
    "on_content_ready",
    "on_video_checked",
    "playthrough_order",
    "recorded_time",
    "recorded_time_by_game",
    "recorded_time_by_playthrough",
    "request_refresh",
    "resolve_recording",
]

REFRESH_JOB = "games.refresh"
# Catches what announces no new content: empty game folders and renames.
REFRESH_INTERVAL = timedelta(minutes=10)
# A first scan is followed by many checks, and one refresh serves all that end within this time.
VIDEO_CHECKED_DELAY = timedelta(seconds=15)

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


def on_video_checked(db: Session) -> None:
    """Called when the length of a video became known: copies are only recognised with it."""
    request_refresh(db, run_after=clock.now() + VIDEO_CHECKED_DELAY)


def request_refresh(db: Session, run_after: datetime | None = None) -> None:
    """Works out games, copies, playthroughs and dates again. Call it last in the transaction.

    For any change to files or lengths that `on_content_ready` does not announce.
    """
    enqueue(
        db,
        REFRESH_JOB,
        RefreshPayload(),
        dedupe_key="library",
        requested_by=APP,
        run_after=run_after,
    )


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


for action in UNDOABLE_ACTIONS:
    undo.register(
        undo.UndoHandler(
            action, current=current_values, restore=restore_values, gives_way=gives_way, is_note=is_note
        )
    )
