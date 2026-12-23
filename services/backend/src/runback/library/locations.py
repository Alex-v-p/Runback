"""Where a content is now. What the owner makes hangs on content, so showing it starts here."""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from runback.games.models import GameAssignment
from runback.library.availability import availability, is_shown
from runback.library.filters import join_library_facts
from runback.media.models import DerivedAsset
from runback.sources.models import Entry, EntryContent


@dataclass(frozen=True)
class Place:
    """An entry that holds a content."""

    id: UUID
    present: bool
    shown: bool
    available: bool


@dataclass(frozen=True)
class Location:
    """The best entry to show for a content. `replaced`: that entry holds other bytes by now."""

    entry_id: UUID
    replaced: bool
    present: bool
    shown: bool


def find_entries_of_contents(db: Session, content_ids: Collection[UUID]) -> dict[UUID, list[Place]]:
    """The entries that hold each content now, the best one to open first."""
    places: dict[UUID, list[Place]] = defaultdict(list)

    if not content_ids:
        return places

    present = Entry.presence == "present"
    can_open = availability() == "available"
    statement = join_library_facts(
        select(
            Entry.content_id,
            Entry.id,
            present.label("present"),
            is_shown().label("shown"),
            can_open.label("available"),
        )
    ).where(Entry.content_id.in_(content_ids))
    best_first = [case((condition, 0), else_=1) for condition in (is_shown(), present, can_open)]

    for row in db.execute(statement.order_by(*best_first, Entry.id)):
        places[row.content_id].append(Place(row.id, row.present, row.shown, row.available))

    return places


def locate_contents(db: Session, content_ids: Iterable[UUID]) -> dict[UUID, Location]:
    wanted = set(content_ids)
    places = find_entries_of_contents(db, wanted)
    locations = {
        content_id: Location(found[0].id, replaced=False, present=found[0].present, shown=found[0].shown)
        for content_id, found in places.items()
    }
    replaced = wanted - locations.keys()

    if not replaced:
        return locations

    # No entry holds these bytes any more: the entry that held them last.
    history = db.execute(
        select(
            EntryContent.content_id,
            Entry.id,
            (Entry.presence == "present").label("present"),
            is_shown().label("shown"),
        )
        .join(Entry, Entry.id == EntryContent.entry_id)
        .where(EntryContent.content_id.in_(replaced))
        .ext(distinct_on(EntryContent.content_id))
        .order_by(EntryContent.content_id, EntryContent.valid_from.desc(), EntryContent.id.desc())
    )

    for row in history:
        locations[row.content_id] = Location(row.id, replaced=True, present=row.present, shown=row.shown)

    return locations


def find_thumbnails_of_games(db: Session, game_ids: Collection[UUID]) -> dict[UUID, UUID]:
    """One ready thumbnail for each game: of the video that was added last, or else another file."""
    if not game_ids:
        return {}

    statement = (
        select(GameAssignment.game_id, DerivedAsset.id)
        .join(Entry, Entry.id == GameAssignment.entry_id)
        .join(DerivedAsset, DerivedAsset.content_id == Entry.content_id)
        .where(
            GameAssignment.game_id.in_(game_ids),
            DerivedAsset.kind == "thumbnail",
            DerivedAsset.state == "ready",
            Entry.presence == "present",
            is_shown(),
        )
        .ext(distinct_on(GameAssignment.game_id))
        .order_by(
            GameAssignment.game_id,
            case((Entry.media_kind == "video", 0), else_=1),
            Entry.first_seen_at.desc(),
            DerivedAsset.id.desc(),
        )
    )

    return {game_id: asset_id for game_id, asset_id in db.execute(statement) if game_id is not None}
