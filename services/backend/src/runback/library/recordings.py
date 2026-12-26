"""A recording as the player needs it, and links that keep working when files or copies change."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from runback.core.errors import NotFound
from runback.games.models import Alignment, Playthrough, Recording, RenditionRole
from runback.library.game_titles import current_games
from runback.library.items import LibraryItem, load_item, load_items
from runback.library.locations import find_entries_of_contents, locate_contents
from runback.library.playback import RecordingCard, ResumePoint, find_neighbours, find_resume
from runback.library.timeline import (
    Timeline,
    current_recording_id,
    load_lengths,
    load_recording_timeline,
    load_timelines,
)

LinkState = Literal["ok", "other_version", "unavailable", "replaced", "missing"]


class RecordingVersion(BaseModel):
    """One file content that shows the recording, in every place where it is."""

    content_id: UUID
    role: RenditionRole
    part_index: int
    alignment: Alignment
    offset_ms: int | None = Field(description="Where this version starts on the recording's timeline.")
    shares_timeline: bool = Field(description="Bookmarks and position carry over to the other such ones.")
    duration_ms: int | None
    resume: ResumePoint | None
    places: list[LibraryItem] = Field(description="The best one to open first.")


class LibraryRecording(BaseModel):
    recording_id: UUID = Field(description="Another id than asked for after a confirmed merge.")
    title: str | None
    game_id: UUID | None = Field(description="Null when unknown, or when its files disagree.")
    game_title: str | None
    playthrough_id: UUID | None
    playthrough_title: str | None
    hidden: bool = Field(description="Every file of it is hidden by the owner.")
    preferred_content_id: UUID | None = Field(description="The version to open; null when no file is left.")
    versions: list[RecordingVersion]
    previous: RecordingCard | None
    next: RecordingCard | None = Field(description="Null without a playthrough: there is no guess.")


class ResolvedLink(BaseModel):
    """Where a link to a second in a recording leads now.

    `other_version`: the linked version cannot be opened, so another copy with a checked alignment
    is used. `unavailable`: the file is known but cannot be opened now. `replaced`: other bytes took
    the place of the linked version, so the second would show something else.
    """

    state: LinkState
    recording_id: UUID
    content_id: UUID
    position_ms: int
    item: LibraryItem | None = Field(description="With `replaced`, the file as it is now.")


def open_recording(db: Session, recording_id: UUID) -> LibraryRecording:
    recording = db.get_one(Recording, current_recording_id(db, recording_id))
    timeline = load_recording_timeline(db, recording.id)
    versions = _versions(db, timeline)
    places = [place for version in versions for place in version.places]
    previous, following = find_neighbours(db, recording.id)
    game = current_games(db, [recording.game_id]).get(recording.game_id) if recording.game_id else None
    playthrough = db.get(Playthrough, recording.playthrough_id) if recording.playthrough_id else None

    return LibraryRecording(
        recording_id=recording.id,
        title=recording.title,
        game_id=game.id if game else None,
        game_title=game.title if game else None,
        playthrough_id=recording.playthrough_id,
        playthrough_title=playthrough.title if playthrough else None,
        hidden=bool(places) and all(place.hidden for place in places),
        preferred_content_id=_preferred_content(versions),
        versions=versions,
        previous=previous,
        next=following,
    )


def _versions(db: Session, timeline: Timeline) -> list[RecordingVersion]:
    content_ids = [rendition.content_id for rendition in timeline.renditions]
    found = find_entries_of_contents(db, content_ids)
    items = {
        item.id: item for item in load_items(db, [place.id for places in found.values() for place in places])
    }
    versions = []

    # Parts in their order, and the original before its copies.
    in_order = sorted(timeline.renditions, key=lambda item: (item.part_index, item.role != "original"))

    for rendition in in_order:
        places = [items[place.id] for place in found[rendition.content_id]]
        versions.append(
            RecordingVersion(
                content_id=rendition.content_id,
                role=rendition.role,
                part_index=rendition.part_index,
                alignment=rendition.alignment,
                offset_ms=rendition.offset_ms,
                shares_timeline=rendition.content_id in timeline.offsets,
                duration_ms=places[0].duration_ms if places else None,
                resume=find_resume(db, timeline, rendition.content_id),
                places=places,
            )
        )

    return versions


def _preferred_content(versions: list[RecordingVersion]) -> UUID | None:
    """What can be opened comes first, then the original, then the first part."""
    with_file = [version for version in versions if version.places]

    if not with_file:
        return None

    best = min(
        with_file,
        key=lambda version: (
            version.places[0].availability != "available",
            version.places[0].hidden,
            version.role != "original",
            version.role == "excerpt",
            version.part_index,
        ),
    )

    return best.content_id


def resolve_link(db: Session, recording_id: UUID, content_id: UUID | None, position_ms: int) -> ResolvedLink:
    """The bytes lead: they say which recording it is, also after a pair was confirmed or undone."""
    if content_id is None:
        recording = open_recording(db, recording_id)

        if recording.preferred_content_id is None:
            raise NotFound("No file of this recording is left in the library.")

        content_id = recording.preferred_content_id

    timeline = load_timelines(db, {content_id}).get(content_id)

    if timeline is None:
        raise NotFound("This video is not in the library.")

    lengths = load_lengths(db, timeline.sharing_with(content_id))
    # A copy that ends earlier, such as an excerpt, does not show this second.
    candidates = {
        candidate_id: place_ms
        for candidate_id, place_ms in timeline.places(position_ms, content_id).items()
        if candidate_id == content_id or place_ms <= (lengths[candidate_id].duration_ms or place_ms)
    }
    places = find_entries_of_contents(db, candidates.keys())

    # The linked version itself first, then its copies.
    for candidate_id in sorted(candidates, key=lambda candidate: candidate != content_id):
        available = [place for place in places[candidate_id] if place.available]

        if available:
            return ResolvedLink(
                state="ok" if candidate_id == content_id else "other_version",
                recording_id=timeline.recording_id,
                content_id=candidate_id,
                position_ms=candidates[candidate_id],
                item=load_item(db, available[0].id),
            )

    location = locate_contents(db, [content_id]).get(content_id)
    state: LinkState = "missing"

    if location is not None and location.replaced:
        state = "replaced"
    elif location is not None and location.present:
        state = "unavailable"

    return ResolvedLink(
        state=state,
        recording_id=timeline.recording_id,
        content_id=content_id,
        position_ms=position_ms,
        item=load_item(db, location.entry_id) if location else None,
    )
