"""Which copies of a recording run on the same timeline, and how to convert a position between them.

`rendition.offset_ms` is where the copy starts on the timeline of the recording, so
`recording position = copy position + offset_ms`. When a pair is confirmed, both renditions sit on
the same recording; when it is undone, each is back on its own.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from runback.core.errors import NotFound
from runback.games.models import Recording, Rendition
from runback.media.models import MediaProbe, ReadableRange

# "Finished" as agreed with design: whichever of the two leaves less to watch.
FINISHED_SHARE = 0.05
FINISHED_REST_MS = 30_000


def is_aligned(rendition: Any) -> ColumnElement[bool]:
    """Whether positions of this copy are valid for the recording. `rendition` may be an alias.

    The original is what the copies are compared with, so it needs no check of its own.
    """
    is_reference = (
        (rendition.role == "original") & (rendition.part_index == 0) & (rendition.alignment != "rejected")
    )

    aligned: ColumnElement[bool] = (rendition.link_state == "accepted") & (
        (rendition.alignment == "verified") | is_reference
    )

    return aligned


@dataclass(frozen=True)
class Timeline:
    """The copies of one recording. `offsets` holds only those with a checked alignment."""

    recording_id: UUID
    renditions: Sequence[Rendition]
    offsets: dict[UUID, int]

    @property
    def original_id(self) -> UUID | None:
        """The whole recording, which the copies are compared with."""
        originals = (
            rendition.content_id
            for rendition in self.renditions
            if rendition.role == "original"
            and rendition.part_index == 0
            and rendition.content_id in self.offsets
        )

        return next(originals, None)

    def convert(self, position_ms: int, from_content_id: UUID, to_content_id: UUID) -> int | None:
        """The same instant in another copy, or None when that is unknown or before its start."""
        if from_content_id == to_content_id:
            return position_ms

        if from_content_id not in self.offsets or to_content_id not in self.offsets:
            return None

        converted = position_ms + self.offsets[from_content_id] - self.offsets[to_content_id]

        return converted if converted >= 0 else None

    def places(self, position_ms: int, content_id: UUID) -> dict[UUID, int]:
        """This instant in every copy that shares the timeline, the given one included."""
        places = {content_id: position_ms}

        for other_id in self.offsets:
            converted = self.convert(position_ms, content_id, other_id)

            if converted is not None:
                places[other_id] = converted

        return places

    def sharing_with(self, content_id: UUID) -> set[UUID]:
        return {content_id, *self.offsets} if content_id in self.offsets else {content_id}


def current_recording_id(db: Session, recording_id: UUID) -> UUID:
    """Follows confirmed merges, so an old link still finds its recording."""
    visited: set[UUID] = set()

    while recording_id not in visited:
        visited.add(recording_id)
        recording = db.get(Recording, recording_id)

        if recording is None:
            raise NotFound("This recording is not in the library.")

        if recording.merged_into_id is None:
            break

        recording_id = recording.merged_into_id

    return recording_id


def load_timelines(db: Session, content_ids: Collection[UUID]) -> dict[UUID, Timeline]:
    """By content. A content that is not a video has none."""
    if not content_ids:
        return {}

    recording_ids = select(Rendition.recording_id).where(Rendition.content_id.in_(content_ids))
    by_recording = _load(db, Rendition.recording_id.in_(recording_ids))

    return {
        rendition.content_id: timeline
        for timeline in by_recording
        for rendition in timeline.renditions
        if rendition.content_id in content_ids
    }


def load_timeline(db: Session, content_id: UUID) -> Timeline:
    timeline = load_timelines(db, {content_id}).get(content_id)

    if timeline is None:
        raise NotFound("This video is not in the library.")

    return timeline


def load_recording_timeline(db: Session, recording_id: UUID) -> Timeline:
    timelines = _load(db, Rendition.recording_id == recording_id)

    return timelines[0] if timelines else Timeline(recording_id, [], {})


def _load(db: Session, condition: ColumnElement[bool]) -> list[Timeline]:
    rows = db.execute(
        select(Rendition, is_aligned(Rendition)).where(condition).order_by(Rendition.part_index, Rendition.id)
    )
    timelines: dict[UUID, tuple[list[Rendition], dict[UUID, int]]] = {}

    for rendition, aligned in rows:
        renditions, offsets = timelines.setdefault(rendition.recording_id, ([], {}))
        renditions.append(rendition)

        if aligned:
            offsets[rendition.content_id] = rendition.offset_ms or 0

    return [
        Timeline(recording_id, renditions, offsets)
        for recording_id, (renditions, offsets) in timelines.items()
    ]


# ---------------------------------------------------------------- length and "finished"


@dataclass(frozen=True)
class Length:
    """`damaged` are the ranges a decoder failed on. Ranges nobody checked count as playable."""

    duration_ms: int | None
    damaged: Sequence[tuple[int, int]] = field(default=())

    def is_finished(self, position_ms: int) -> bool:
        if self.duration_ms is None:
            return False

        playable = self._playable_after(0)
        rest = self._playable_after(position_ms)

        return rest <= 0 or rest < min(playable * FINISHED_SHARE, FINISHED_REST_MS)

    def _playable_after(self, position_ms: int) -> int:
        assert self.duration_ms is not None
        damaged = 0
        counted_to = position_ms

        # Sorted by start; overlapping ranges count once.
        for start, end in sorted(self.damaged):
            start = max(start, counted_to)
            end = min(end, self.duration_ms)

            if end > start:
                damaged += end - start
                counted_to = end

        return self.duration_ms - position_ms - damaged


def load_lengths(db: Session, content_ids: Collection[UUID]) -> dict[UUID, Length]:
    if not content_ids:
        return {}

    durations = dict(
        db.execute(
            select(MediaProbe.content_id, MediaProbe.duration_ms).where(
                MediaProbe.content_id.in_(content_ids)
            )
        ).all()
    )
    damaged: dict[UUID, list[tuple[int, int]]] = {}
    ranges = db.execute(
        select(ReadableRange.content_id, ReadableRange.start_ms, ReadableRange.end_ms).where(
            ReadableRange.content_id.in_(content_ids), ReadableRange.state == "failed"
        )
    )

    for content_id, start_ms, end_ms in ranges:
        damaged.setdefault(content_id, []).append((start_ms, end_ms))

    return {
        content_id: Length(durations.get(content_id), damaged.get(content_id, ()))
        for content_id in content_ids
    }
