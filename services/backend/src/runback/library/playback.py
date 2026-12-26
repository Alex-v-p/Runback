"""Where the owner was: positions, continue watching, the next session and recent items.

None of this is recorded in the activity history: watching is not a change to the library.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, case, exists, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.orm import Session, aliased

from runback.core import clock
from runback.core.db import Json
from runback.core.errors import InvalidRequest, NotFound
from runback.core.pagination import Page
from runback.games.models import Playthrough, Recording, Rendition
from runback.games.watched import mark_finished
from runback.library.availability import is_shown
from runback.library.inputs import Milliseconds, PageNumber
from runback.library.items import LibraryItem, load_items
from runback.library.locations import find_entries_of_contents
from runback.library.models import OpenedItem, PlaybackPosition
from runback.library.paging import make_cursor, read_cursor_values, read_instant
from runback.library.timeline import (
    Length,
    Timeline,
    current_recording_id,
    is_aligned,
    load_lengths,
    load_recording_timeline,
    load_timeline,
    load_timelines,
)
from runback.media.models import MediaProbe
from runback.sources.models import Entry

# Less than this is only a look at the start.
STARTED_MS = 10_000

# Encoding a video again can change its length a little. Two copies that end this close to each other
# end at the same place.
SAME_END_MS = 1_000

# How many finished recordings are looked at to find sessions to go on with.
RECENTLY_FINISHED = 100


class PositionInput(BaseModel):
    position_ms: Milliseconds
    duration_ms: Milliseconds | None = Field(
        None, description="As the player sees it. Only used while the app does not know the length."
    )
    ended: bool = Field(False, description="The player reached the end of what can be played.")
    entry_id: UUID | None = Field(None, description="The file that is playing, for the recent items.")


class ResumePoint(BaseModel):
    """On the timeline of the version that was asked for."""

    content_id: UUID
    position_ms: int
    finished: bool
    updated_at: datetime
    watched_content_id: UUID = Field(description="The version in which the owner was last.")


class ContinueItem(BaseModel):
    recording_id: UUID
    recording_title: str | None
    item: LibraryItem
    position_ms: int
    duration_ms: int | None
    watched_at: datetime


class RecordingCard(BaseModel):
    recording_id: UUID
    title: str | None
    item: LibraryItem


class NextSession(BaseModel):
    playthrough_id: UUID
    playthrough_title: str
    finished_recording_id: UUID
    finished_at: datetime
    next: RecordingCard


class OpenedInput(BaseModel):
    page_number: PageNumber | None = Field(None, description="The page of a PDF that is open.")


class RecentItem(BaseModel):
    item: LibraryItem
    opened_at: datetime


# ---------------------------------------------------------------- positions


def save_position(db: Session, content_id: UUID, given: PositionInput) -> ResumePoint:
    """The last write wins, whichever device it comes from."""
    timeline = load_timeline(db, content_id)
    known = load_lengths(db, [content_id])[content_id]
    length = Length(known.duration_ms or given.duration_ms, known.damaged)
    position_ms = given.position_ms

    if length.duration_ms is not None:
        position_ms = min(position_ms, length.duration_ms)

    values = {
        "position_ms": position_ms,
        "duration_ms": length.duration_ms,
        "finished": given.ended or length.is_finished(position_ms),
        "updated_at": clock.now(),
    }
    statement = insert(PlaybackPosition).values(content_id=content_id, **values)
    # Playing on brings a dismissed recording back; saving the same place again does not.
    played_on = PlaybackPosition.position_ms != statement.excluded.position_ms
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[PlaybackPosition.content_id],
            set_={**values, "dismissed_at": case((played_on, None), else_=PlaybackPosition.dismissed_at)},
        )
    )
    _remember_opened(db, _playing_entry(db, content_id, given.entry_id), None)

    if values["finished"]:
        mark_finished(db, _recordings_that_ended(db, timeline, content_id))

    resume = find_resume(db, timeline, content_id)
    assert resume is not None

    return resume


def _recordings_that_ended(db: Session, timeline: Timeline, content_id: UUID) -> set[UUID]:
    """The one made for this file, which it is again after taking a copy apart. Also the one that shows it,
    unless this is an excerpt that ends earlier or a copy of which nobody knows where it ends.
    """
    rendition = next(item for item in timeline.renditions if item.content_id == content_id)
    found: set[UUID] = set()

    if rendition.home_recording_id is not None:
        found.add(rendition.home_recording_id)

    if rendition.role == "original":
        found.add(timeline.recording_id)
    elif timeline.original_id in timeline.sharing_with(content_id):
        place_in_original = find_resume(db, timeline, timeline.original_id)

        if place_in_original is not None and place_in_original.finished:
            found.add(timeline.recording_id)

    return found


def _playing_entry(db: Session, content_id: UUID, entry_id: UUID | None) -> UUID | None:
    places = [place.id for place in find_entries_of_contents(db, [content_id])[content_id]]

    return entry_id if entry_id in places else next(iter(places), None)


def read_position(db: Session, content_id: UUID) -> ResumePoint | None:
    return find_resume(db, load_timeline(db, content_id), content_id)


def find_resume(db: Session, timeline: Timeline, content_id: UUID) -> ResumePoint | None:
    """The latest position among the copies with a checked alignment, shifted to this version."""
    positions = db.scalars(
        select(PlaybackPosition)
        .where(PlaybackPosition.content_id.in_(timeline.sharing_with(content_id)))
        .order_by(PlaybackPosition.updated_at.desc(), PlaybackPosition.content_id.desc())
        .execution_options(populate_existing=True)
    ).all()
    lengths = load_lengths(db, {content_id, *(position.content_id for position in positions)})
    length = lengths[content_id]
    end_ms = length.duration_ms

    for position in positions:
        converted = timeline.convert(position.position_ms, position.content_id, content_id)

        if converted is None:
            continue

        watched_length_ms = lengths[position.content_id].duration_ms or position.duration_ms
        ends_together = position.content_id == content_id or _end_together(
            timeline, position.content_id, watched_length_ms, content_id, end_ms
        )
        beyond_the_end_ms = 0 if end_ms is None else converted - end_ms

        # An excerpt may not contain the place where the owner was.
        if beyond_the_end_ms > (SAME_END_MS if ends_together else 0):
            continue

        position_ms = converted if end_ms is None else min(converted, end_ms)
        finished = position.finished if ends_together else length.is_finished(position_ms)

        return ResumePoint(
            content_id=content_id,
            position_ms=position_ms,
            finished=finished or beyond_the_end_ms > 0,
            updated_at=position.updated_at,
            watched_content_id=position.content_id,
        )

    return None


def _end_together(
    timeline: Timeline,
    watched_id: UUID,
    watched_length_ms: int | None,
    shown_id: UUID,
    shown_length_ms: int | None,
) -> bool:
    """Whether finishing one copy finishes the other. Not so for an excerpt."""
    if watched_length_ms is None or shown_length_ms is None:
        return False

    watched_end_ms = timeline.convert(watched_length_ms, watched_id, shown_id)

    return watched_end_ms is not None and abs(watched_end_ms - shown_length_ms) <= SAME_END_MS


# ---------------------------------------------------------------- the end of an excerpt


@dataclass(frozen=True)
class CopyToOpen:
    entry_id: UUID
    position_ms: int


def _find_unfinished_excerpts(db: Session) -> dict[UUID, CopyToOpen]:
    """Excerpts that were watched to their end, with the copy in which the recording goes on.

    `PlaybackPosition.finished` is about one copy. An excerpt that ends well before the original does
    not finish the recording, as long as there is a file that shows what comes after it.
    """
    original = aliased(Rendition)
    original_probe = aliased(MediaProbe)
    excerpt_length_ms = func.coalesce(
        MediaProbe.duration_ms, PlaybackPosition.duration_ms, PlaybackPosition.position_ms
    )
    excerpt_end_ms = excerpt_length_ms + func.coalesce(Rendition.offset_ms, 0)
    original_end_ms = original_probe.duration_ms + func.coalesce(original.offset_ms, 0)
    positions = db.scalars(
        select(PlaybackPosition)
        .join(Rendition, Rendition.content_id == PlaybackPosition.content_id)
        .join(original, original.recording_id == Rendition.recording_id)
        .join(original_probe, original_probe.content_id == original.content_id)
        .outerjoin(MediaProbe, MediaProbe.content_id == PlaybackPosition.content_id)
        .where(
            PlaybackPosition.finished,
            original.role == "original",
            original.part_index == 0,
            original.content_id != Rendition.content_id,
            is_aligned(original),
            is_aligned(Rendition),
            excerpt_end_ms + SAME_END_MS < original_end_ms,
        )
    ).all()

    if not positions:
        return {}

    timelines = load_timelines(db, {position.content_id for position in positions})
    content_ids = {content_id for timeline in timelines.values() for content_id in timeline.offsets}
    entries = find_entries_of_contents(db, content_ids)
    lengths = load_lengths(db, content_ids)
    unfinished: dict[UUID, CopyToOpen] = {}

    for position in positions:
        timeline = timelines[position.content_id]
        places = _places_after_an_excerpt(timeline, position, lengths)

        for content_id, position_ms in places.items():
            entry = next((found for found in entries[content_id] if found.shown and found.present), None)

            if entry is not None:
                unfinished[position.content_id] = CopyToOpen(entry.id, position_ms)
                break

    return unfinished


def _places_after_an_excerpt(
    timeline: Timeline, position: PlaybackPosition, lengths: dict[UUID, Length]
) -> dict[UUID, int]:
    """The place in every copy that goes on after it, the original first. Empty at the real end."""
    excerpt_id = position.content_id
    excerpt_length_ms = lengths[excerpt_id].duration_ms or position.duration_ms or position.position_ms
    places = {
        content_id: position_ms
        for content_id, position_ms in timeline.places(position.position_ms, excerpt_id).items()
        if lengths[content_id].duration_ms is not None
        and not lengths[content_id].is_finished(position_ms)
        and not _end_together(
            timeline, excerpt_id, excerpt_length_ms, content_id, lengths[content_id].duration_ms
        )
    }
    original_id = timeline.original_id

    if original_id is None or original_id not in places:
        return {}

    return {original_id: places[original_id], **places}


# ---------------------------------------------------------------- continue watching


def list_continue_watching(db: Session, *, limit: int, cursor: str | None) -> Page[ContinueItem]:
    """Started and unfinished recordings, last watched first. Copies on one timeline are one item.

    When the copy that was watched is hidden or gone, the item is another copy that shows the place.
    After the end of an excerpt, it is the copy in which the recording goes on.
    """
    after_excerpts = {
        content_id: copy
        for content_id, copy in _find_unfinished_excerpts(db).items()
        if copy.position_ms >= STARTED_MS
    }
    is_started = ~PlaybackPosition.finished & (PlaybackPosition.position_ms >= STARTED_MS)
    newer = aliased(PlaybackPosition)
    other = aliased(Rendition)
    watched_later_in_a_copy = exists(
        select(newer.content_id)
        .join(other, other.content_id == newer.content_id)
        .where(
            other.recording_id == Rendition.recording_id,
            other.content_id != Rendition.content_id,
            is_aligned(other),
            is_aligned(Rendition),
            tuple_(newer.updated_at, newer.content_id)
            > tuple_(PlaybackPosition.updated_at, PlaybackPosition.content_id),
        )
    )
    # Written with the entry inside, so hidden files and files that are gone do not appear.
    has_a_file = exists(
        select(Entry.id).where(
            Entry.content_id == PlaybackPosition.content_id, Entry.presence == "present", is_shown()
        )
    )
    copy = aliased(Rendition)
    place_in_copy = (
        PlaybackPosition.position_ms
        + func.coalesce(Rendition.offset_ms, 0)
        - func.coalesce(copy.offset_ms, 0)
    )
    # The same rule as `_choose_copies`.
    has_a_file_of_a_copy = exists(
        select(Entry.id)
        .join(copy, copy.content_id == Entry.content_id)
        .outerjoin(MediaProbe, MediaProbe.content_id == copy.content_id)
        .where(
            copy.recording_id == Rendition.recording_id,
            copy.content_id != Rendition.content_id,
            is_aligned(copy),
            is_aligned(Rendition),
            Entry.presence == "present",
            is_shown(),
            place_in_copy >= 0,
            place_in_copy <= func.coalesce(MediaProbe.duration_ms, place_in_copy),
        )
    )
    statement = (
        select(PlaybackPosition, Recording.id, Recording.title)
        .join(Rendition, Rendition.content_id == PlaybackPosition.content_id)
        .join(Recording, Recording.id == Rendition.recording_id)
        .where(
            is_started | PlaybackPosition.content_id.in_(after_excerpts),
            PlaybackPosition.dismissed_at.is_(None),
            has_a_file | has_a_file_of_a_copy,
            ~watched_later_in_a_copy,
        )
        .order_by(PlaybackPosition.updated_at.desc(), PlaybackPosition.content_id.desc())
        .limit(limit + 1)
    )

    if cursor is not None:
        last_time, last_id = read_cursor_values("continue", [read_instant, UUID], cursor)
        statement = statement.where(
            tuple_(PlaybackPosition.updated_at, PlaybackPosition.content_id) < tuple_(last_time, last_id)
        )

    rows = db.execute(statement).all()
    page = rows[:limit]
    copies = after_excerpts | _choose_copies(
        db, [position for position, _, _ in page if position.content_id not in after_excerpts]
    )
    items = {
        item.id: item
        for item in load_items(db, [copies[position.content_id].entry_id for position, _, _ in page])
    }
    last = page[-1][0] if len(rows) > limit else None

    return Page[ContinueItem](
        items=[
            ContinueItem(
                recording_id=recording_id,
                recording_title=title,
                item=items[copies[position.content_id].entry_id],
                position_ms=copies[position.content_id].position_ms,
                duration_ms=items[copies[position.content_id].entry_id].duration_ms or position.duration_ms,
                watched_at=position.updated_at,
            )
            for position, recording_id, title in page
        ],
        next_cursor=make_cursor("continue", [last.updated_at, last.content_id]) if last else None,
    )


def _choose_copies(db: Session, positions: Sequence[PlaybackPosition]) -> dict[UUID, CopyToOpen]:
    """By watched content: that version itself, or else the first copy that shows the same place."""
    timelines = load_timelines(db, {position.content_id for position in positions})
    content_ids = {
        content_id
        for watched_id, timeline in timelines.items()
        for content_id in timeline.sharing_with(watched_id)
    }
    entries = find_entries_of_contents(db, content_ids)
    lengths = load_lengths(db, content_ids)
    chosen: dict[UUID, CopyToOpen] = {}

    for position in positions:
        watched_id = position.content_id
        places = timelines[watched_id].places(position.position_ms, watched_id)

        # The watched version is the first of the places.
        for content_id, position_ms in places.items():
            entry = next((found for found in entries[content_id] if found.shown and found.present), None)
            length_ms = lengths[content_id].duration_ms
            shows_place = content_id == watched_id or length_ms is None or position_ms <= length_ms

            if entry is not None and shows_place:
                chosen[watched_id] = CopyToOpen(entry.id, position_ms)
                break

    return chosen


def dismiss_from_continue_watching(db: Session, recording_id: UUID, *, dismissed: bool) -> None:
    """Takes the recording out of the list, or puts it back. The position itself always stays."""
    timeline = load_recording_timeline(db, current_recording_id(db, recording_id))
    db.execute(
        update(PlaybackPosition)
        .where(PlaybackPosition.content_id.in_([item.content_id for item in timeline.renditions]))
        .values(dismissed_at=clock.now() if dismissed else None)
        .execution_options(synchronize_session=False)
    )


# ---------------------------------------------------------------- the order of a playthrough


def find_neighbours(db: Session, recording_id: UUID) -> tuple[RecordingCard | None, RecordingCard | None]:
    """The previous and next recording of the same playthrough. Without one there is no guess."""
    recording = db.get_one(Recording, recording_id)

    if recording.playthrough_id is None:
        return None, None

    ordered = _ordered_playthroughs(db, [recording.playthrough_id])[recording.playthrough_id]
    ids = [found.id for found, _ in ordered]
    place = ids.index(recording_id)
    before = next((step for step in reversed(ordered[:place]) if step[1] is not None), None)
    following = next((step for step in ordered[place + 1 :] if step[1] is not None), None)
    items = {
        item.id: item
        for item in load_items(db, [step[1] for step in (before, following) if step and step[1]])
    }

    return _card(before, items), _card(following, items)


type PlaythroughStep = tuple[Recording, UUID | None]


def _ordered_playthroughs(
    db: Session, playthrough_ids: Collection[UUID]
) -> dict[UUID, list[PlaythroughStep]]:
    """Every recording with the entry to open, or None when it has no file that lists may show.

    The owner's order first, then the date of play, then the file name in natural order.
    """
    recordings = db.scalars(
        select(Recording).where(
            Recording.playthrough_id.in_(playthrough_ids), Recording.merged_into_id.is_(None)
        )
    ).all()
    contents = db.execute(
        select(Rendition.recording_id, Rendition.content_id)
        .where(Rendition.recording_id.in_([recording.id for recording in recordings]))
        # The original first: it is the best one to open and to take the name from.
        .order_by(case((Rendition.role == "original", 0), else_=1), Rendition.part_index, Rendition.id)
    ).all()
    places = find_entries_of_contents(db, {content_id for _, content_id in contents})
    entry_by_recording: dict[UUID, UUID] = {}
    any_entry_by_recording: dict[UUID, UUID] = {}

    for recording_id, content_id in contents:
        for place in places[content_id]:
            any_entry_by_recording.setdefault(recording_id, place.id)

            if place.shown and place.present:
                entry_by_recording.setdefault(recording_id, place.id)

    sort_keys = dict(
        db.execute(
            select(Entry.id, Entry.sort_key).where(Entry.id.in_(any_entry_by_recording.values()))
        ).all()
    )

    def order(recording: Recording) -> tuple[bool, int, bool, datetime, str, str]:
        any_entry = any_entry_by_recording.get(recording.id)

        return (
            recording.position is None,
            recording.position or 0,
            recording.recorded_local is None,
            recording.recorded_local or datetime.min,
            sort_keys[any_entry] if any_entry else "",
            str(recording.id),
        )

    ordered: dict[UUID, list[PlaythroughStep]] = {playthrough_id: [] for playthrough_id in playthrough_ids}

    for recording in sorted(recordings, key=order):
        assert recording.playthrough_id is not None
        ordered[recording.playthrough_id].append((recording, entry_by_recording.get(recording.id)))

    return ordered


def _card(step: PlaythroughStep | None, items: dict[UUID, LibraryItem]) -> RecordingCard | None:
    if step is None:
        return None

    recording, entry_id = step

    if entry_id is None:
        return None

    return RecordingCard(recording_id=recording.id, title=recording.title, item=items[entry_id])


def list_next_sessions(db: Session, *, limit: int) -> list[NextSession]:
    """For each playthrough whose last watched recording is finished: the one that follows it."""
    unfinished_excerpts = _find_unfinished_excerpts(db).keys()
    latest = (
        select(
            Recording.playthrough_id,
            Recording.id.label("recording_id"),
            (
                _finishes_the_recording(unfinished_excerpts)
                # A short look at a session that was finished does not take that back.
                | (Recording.ever_finished & (PlaybackPosition.position_ms < STARTED_MS))
            ).label("finished"),
            PlaybackPosition.updated_at,
        )
        .join(Rendition, Rendition.recording_id == Recording.id)
        .join(PlaybackPosition, PlaybackPosition.content_id == Rendition.content_id)
        .where(
            Recording.playthrough_id.is_not(None),
            # A short look at the start does not count, as in "continue watching".
            PlaybackPosition.finished
            | (PlaybackPosition.position_ms >= STARTED_MS)
            | Recording.ever_finished,
        )
        .ext(distinct_on(Recording.playthrough_id))
        .order_by(
            Recording.playthrough_id,
            PlaybackPosition.updated_at.desc(),
            PlaybackPosition.content_id.desc(),
        )
        .subquery()
    )
    finished = db.execute(
        select(latest).where(latest.c.finished).order_by(latest.c.updated_at.desc()).limit(RECENTLY_FINISHED)
    ).all()

    if not finished:
        return []

    ordered = _ordered_playthroughs(db, [row.playthrough_id for row in finished])
    titles = dict(
        db.execute(select(Playthrough.id, Playthrough.title).where(Playthrough.id.in_(ordered.keys()))).all()
    )
    recording_ids = [step[0].id for steps in ordered.values() for step in steps]
    watched = _watched_recordings(db, recording_ids, unfinished_excerpts)
    found = []

    for row in finished:
        steps = ordered[row.playthrough_id]
        place = next(
            (index for index, step in enumerate(steps) if step[0].id == row.recording_id), len(steps)
        )
        # A session that was watched already is not "next", even if the owner jumped back.
        following = next(
            (step for step in steps[place + 1 :] if step[1] is not None and step[0].id not in watched), None
        )

        if following is not None:
            found.append((row, following))

    found = found[:limit]
    items = {item.id: item for item in load_items(db, [step[1] for _, step in found if step[1]])}
    result = []

    for row, following in found:
        card = _card(following, items)
        assert card is not None
        result.append(
            NextSession(
                playthrough_id=row.playthrough_id,
                playthrough_title=titles[row.playthrough_id],
                finished_recording_id=row.recording_id,
                finished_at=row.updated_at,
                next=card,
            )
        )

    return result


def _finishes_the_recording(unfinished_excerpts: Collection[UUID]) -> ColumnElement[bool]:
    return PlaybackPosition.finished & PlaybackPosition.content_id.not_in(unfinished_excerpts)


def _watched_recordings(
    db: Session, recording_ids: Collection[UUID], unfinished_excerpts: Collection[UUID]
) -> set[UUID]:
    return set(
        db.scalars(
            select(Rendition.recording_id)
            .join(PlaybackPosition, PlaybackPosition.content_id == Rendition.content_id)
            .where(Rendition.recording_id.in_(recording_ids), _finishes_the_recording(unfinished_excerpts))
        )
    )


# ---------------------------------------------------------------- recent items


def mark_opened(db: Session, entry_id: UUID, given: OpenedInput) -> None:
    entry = db.get(Entry, entry_id)

    if entry is None:
        raise NotFound("This file is not in the library.")

    if given.page_number is not None and entry.media_kind != "pdf":
        raise InvalidRequest("Only a PDF has pages.", code="no_pages")

    position: Json | None = None

    if given.page_number is not None:
        # With the version, because another one may have other pages.
        position = {"page_number": given.page_number, "content_id": str(entry.content_id)}

    _remember_opened(db, entry_id, position)


def _remember_opened(db: Session, entry_id: UUID | None, position: Json | None) -> None:
    if entry_id is None:
        return

    statement = insert(OpenedItem).values(entry_id=entry_id, opened_at=clock.now(), position=position)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[OpenedItem.entry_id],
            set_={
                "opened_at": statement.excluded.opened_at,
                # Opening a PDF without naming a page keeps the page of last time.
                "position": func.coalesce(statement.excluded.position, OpenedItem.position),
            },
        )
    )


def list_recent(db: Session, *, limit: int, cursor: str | None) -> Page[RecentItem]:
    statement = (
        select(OpenedItem.entry_id, OpenedItem.opened_at)
        .join(Entry, Entry.id == OpenedItem.entry_id)
        .where(is_shown(), Entry.presence == "present")
        .order_by(OpenedItem.opened_at.desc(), OpenedItem.entry_id.desc())
        .limit(limit + 1)
    )

    if cursor is not None:
        last_time, last_id = read_cursor_values("recent", [read_instant, UUID], cursor)
        statement = statement.where(
            tuple_(OpenedItem.opened_at, OpenedItem.entry_id) < tuple_(last_time, last_id)
        )

    rows = db.execute(statement).all()
    page = rows[:limit]
    opened_at = {row.entry_id: row.opened_at for row in page}
    items = load_items(db, [row.entry_id for row in page])

    return Page[RecentItem](
        items=[RecentItem(item=item, opened_at=opened_at[item.id]) for item in items],
        next_cursor=make_cursor("recent", [page[-1].opened_at, page[-1].entry_id])
        if len(rows) > limit
        else None,
    )
