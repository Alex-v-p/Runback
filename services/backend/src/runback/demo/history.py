"""Makes a demo history: watching, bookmarks, notes, answers, corrections and undo.

    docker compose exec api python -m runback.demo.history

Run it once, after the first check is finished and the worker is quiet. Everything goes through the
same functions as a click in the app, so pages show what they would show for a real owner. It takes
the same files in the same order every time, and is one transaction: all of it or nothing.

Public functions of other features that it calls: `library.items.list_items`; `library.playback`
(save_position, mark_opened); `library.bookmarks` (add_bookmark, bookmark_files, change_bookmark,
remove_bookmark); `library.notes` (add_note, change_note, remove_note); `library.undo.undo`;
`games.decisions` (review_recordings, correct_game, rename_game, add_alias); `activity.undo.undo`;
`activity.service` (record, find_by_idempotency_key); `jobs.service.find_jobs`.
"""

import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity import undo as activity_undo
from runback.activity.service import APP, OWNER, find_by_idempotency_key, record
from runback.core.config import get_settings
from runback.core.db import session_scope
from runback.demo.area import DemoArea
from runback.demo.database import connected, demo_source_ids
from runback.demo.proof import DemoRefused
from runback.games import decisions
from runback.games.service import REFRESH_JOB
from runback.jobs.service import find_jobs
from runback.library import bookmarks, notes, playback
from runback.library import undo as library_undo
from runback.library.items import ItemListQuery, LibraryItem, list_items
from runback.sources.scan_requests import SCAN_KIND

logger = logging.getLogger("runback.demo")

HISTORY_KEY = "demo.history"

# Enough to fill "Continue watching" and its further pages, when the library is large enough.
STARTED = 70
FINISHED = 20
OPENED = 25
BOOKMARKED = 45
BOOKMARKED_FILES = 200
NOTED = 24
ANSWERED = 30


@dataclass
class Made:
    started: int = 0
    finished: int = 0
    opened: int = 0
    bookmarks: int = 0
    notes: int = 0
    answers: int = 0
    corrections: int = 0
    undone: int = 0


def make_history(db: Session) -> Made | None:
    """None when this library has its history already."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(HISTORY_KEY, 0))))

    if find_by_idempotency_key(db, HISTORY_KEY) is not None:
        return None

    _require_quiet(db)
    items = _demo_items(db)
    videos = _one_per_recording(items)

    if not videos:
        raise DemoRefused("There are no videos to watch yet. Wait until the first check is finished.")

    made = Made()
    _watch(db, videos, items, made)
    _bookmark(db, videos, items, made)
    _write_notes(db, videos, made)
    _answer_and_correct(db, videos, made)

    record(
        db,
        actor=APP,
        action="demo.history_made",
        target_type="library",
        summary="Made the demo history",
        source="demo",
        idempotency_key=HISTORY_KEY,
    )

    return made


def _require_quiet(db: Session) -> None:
    """A check or a new look at the games would change what gets picked."""
    for kind in (SCAN_KIND, REFRESH_JOB):
        if find_jobs(db, limit=1, kind=kind, states=("queued", "running")):
            raise DemoRefused("Runback is still looking at the library. Try again when it is done.")


def _demo_items(db: Session) -> list[LibraryItem]:
    """Every file of the demo sources, ordered by source and path: the same order on every run."""
    found: list[LibraryItem] = []

    for source_id in demo_source_ids(db):
        cursor = None
        of_source: list[LibraryItem] = []

        while True:
            query = ItemListQuery(source_id=[source_id], kind="file", sort="path", limit=200, cursor=cursor)
            page = list_items(db, query)
            of_source += page.items
            cursor = page.next_cursor

            if cursor is None:
                break

        found += sorted(of_source, key=lambda item: item.path)

    if any(item.media_kind == "video" and item.content_state in (None, "pending") for item in found):
        raise DemoRefused("Some videos are still being read. Try again when the worker is quiet.")

    return found


def _one_per_recording(items: Sequence[LibraryItem]) -> list[LibraryItem]:
    """The videos with a known length, without the second copy of one."""
    videos: list[LibraryItem] = []
    seen: set[object] = set()

    for item in items:
        if item.media_kind != "video" or not item.duration_ms or item.recording_id is None:
            continue

        if item.recording_id not in seen and item.content_id not in seen:
            videos.append(item)
            seen.update((item.recording_id, item.content_id))

    return videos


def _watch(db: Session, videos: list[LibraryItem], items: list[LibraryItem], made: Made) -> None:
    # The longest first, so that the places in them are worth going back to.
    longest_first = sorted(videos, key=lambda item: -(item.duration_ms or 0))

    for number, video in enumerate(longest_first[: STARTED + FINISHED]):
        assert video.content_id is not None
        length = video.duration_ms or 0
        ended = number % 4 == 3 and made.finished < FINISHED
        position = length if ended else length * (20 + number % 50) // 100
        given = playback.PositionInput(
            position_ms=position, duration_ms=length, ended=ended, entry_id=video.id
        )
        playback.save_position(db, video.content_id, given)

        if ended:
            made.finished += 1
        else:
            made.started += 1

    others = [item for item in items if item.media_kind in ("image", "pdf")]

    for item in others[:OPENED]:
        playback.mark_opened(db, item.id, playback.OpenedInput(page_number=None))
        made.opened += 1


def _bookmark(db: Session, videos: list[LibraryItem], items: list[LibraryItem], made: Made) -> None:
    added = []

    for number, video in enumerate(videos[:BOOKMARKED]):
        length = video.duration_ms or 0

        for share in (25, 60) if number % 4 == 0 else (25,):
            given = bookmarks.BookmarkInput(
                content_id=video.content_id,
                position_ms=length * share // 100,
                title=f"Demo moment {number + 1}" if number % 3 else None,
                note="Worth seeing again." if number % 5 == 0 else None,
            )
            added.append(bookmarks.add_bookmark(db, given).bookmark.id)
            made.bookmarks += 1

    pictures = [item.id for item in items if item.media_kind == "image"][:BOOKMARKED_FILES]

    if pictures:
        made.bookmarks += bookmarks.bookmark_files(db, pictures).added

    # One renamed and one removed, both taken back, and one of each that stays.
    for position, bookmark_id in enumerate(added[:2]):
        change = bookmarks.change_bookmark(db, bookmark_id, {"title": f"Renamed moment {position + 1}"})

        if position == 0 and change.event_id is not None:
            library_undo.undo(db, change.event_id)
            made.undone += 1

    for position, bookmark_id in enumerate(added[2:4]):
        removal = bookmarks.remove_bookmark(db, bookmark_id)

        if position == 0:
            library_undo.undo(db, removal.event_id)
            made.undone += 1


def _write_notes(db: Session, videos: list[LibraryItem], made: Made) -> None:
    added = []

    for number, video in enumerate(videos[:NOTED]):
        body = f"Demo note {number + 1}: what happened here, in a few words."

        if number % 6 == 0:
            body = " ".join([body] * 40)

        given = notes.NoteInput(recording_id=video.recording_id, content_id=video.content_id, body=body)
        added.append(notes.add_note(db, given).note.id)
        made.notes += 1

    if len(added) >= 3:
        notes.change_note(db, added[0], "Demo note 1, written again.")
        change = notes.change_note(db, added[1], "Demo note 2, a change that was taken back.")

        if change.event_id is not None:
            library_undo.undo(db, change.event_id)
            made.undone += 1

        notes.remove_note(db, added[2])


def _answer_and_correct(db: Session, videos: list[LibraryItem], made: Made) -> None:
    """Says yes to suggested games, gives some videos another game, and takes one of those back."""
    suggested = [video for video in videos if video.game is not None and video.game.origin == "suggested"]
    confirmed = [
        decisions.ReviewItem(recording_id=video.recording_id)
        for video in suggested[:ANSWERED]
        if video.recording_id is not None
    ]

    if confirmed:
        decisions.review_recordings(db, confirmed, actor=OWNER)
        made.answers = len(confirmed)

    others = [video for video in videos if video not in suggested[:ANSWERED]]

    for number, video in enumerate(others[:3]):
        assert video.recording_id is not None
        target = decisions.CorrectionTarget(scope="recording", ids=(video.recording_id,))
        choice = decisions.GameChoice(new_title=f"Corrected Demo Game {number + 1}")
        saved = decisions.correct_game(db, target, choice, actor=OWNER)
        made.corrections += 1

        if number == 1:
            activity_undo.undo(db, saved.event_id, actor=OWNER, source="demo")
            made.undone += 1
        elif number == 2 and saved.game_id is not None:
            decisions.rename_game(db, saved.game_id, "Corrected Demo Game, renamed", actor=OWNER)
            decisions.add_alias(db, saved.game_id, "CDG", actor=OWNER)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    try:
        DemoArea.open(get_settings())

        with connected(), session_scope() as db:
            made = make_history(db)
    except DemoRefused as refusal:
        logger.error("%s", refusal)
        return 1

    logger.info("%s", made or "This library has its demo history already; nothing was added")
    return 0


if __name__ == "__main__":
    sys.exit(main())
