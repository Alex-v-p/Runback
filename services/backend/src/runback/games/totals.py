"""Recorded time. The only place that adds up lengths, so that every total in the app agrees.

A recording counts once, however many confirmed copies it has. A copy whose pictures do not match its
original counts by itself until the owner decides. Gaps, images and PDFs never count.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.games.models import CopyCandidate, Recording, Rendition
from runback.media.models import MediaProbe
from runback.sources.models import Entry, Source


@dataclass(frozen=True)
class RecordedTime:
    total_ms: int = 0
    # Part of the total that is counted twice if every open copy suggestion is right.
    maybe_twice_ms: int = 0
    # Part of the total from files the owner hid.
    hidden_ms: int = 0
    recordings: int = 0
    # Recordings that add nothing because their length is not known (yet).
    unknown_length: int = 0


@dataclass(frozen=True)
class _Piece:
    """Something that counts by itself: a recording, or a copy that does not match it."""

    recording_id: UUID
    duration_ms: int | None
    hidden: bool
    is_recording: bool


def recorded_time_by_game(db: Session, game_ids: Collection[UUID] | None = None) -> dict[UUID, RecordedTime]:
    query = select(Recording.id, Recording.game_id).where(
        Recording.game_id.is_not(None), Recording.merged_into_id.is_(None)
    )

    if game_ids is not None:
        query = query.where(Recording.game_id.in_(game_ids))

    return _by_group(db, {recording_id: group for recording_id, group in db.execute(query) if group})


def recorded_time_by_playthrough(
    db: Session, playthrough_ids: Collection[UUID] | None = None
) -> dict[UUID, RecordedTime]:
    query = select(Recording.id, Recording.playthrough_id).where(
        Recording.playthrough_id.is_not(None), Recording.merged_into_id.is_(None)
    )

    if playthrough_ids is not None:
        query = query.where(Recording.playthrough_id.in_(playthrough_ids))

    return _by_group(db, {recording_id: group for recording_id, group in db.execute(query) if group})


def recorded_time(db: Session, recording_ids: Iterable[UUID]) -> RecordedTime:
    """For any selection of recordings."""
    wanted = set(recording_ids)

    return _sum(_pieces(db, wanted), _open_copies(db))


def recording_lengths(db: Session, recording_ids: Collection[UUID]) -> dict[UUID, int | None]:
    """The length of each recording itself, without copies that do not match it."""
    return {
        piece.recording_id: piece.duration_ms for piece in _pieces(db, recording_ids) if piece.is_recording
    }


def _by_group(db: Session, group_of: dict[UUID, UUID]) -> dict[UUID, RecordedTime]:
    groups: dict[UUID, list[_Piece]] = defaultdict(list)

    for piece in _pieces(db, group_of.keys()):
        groups[group_of[piece.recording_id]].append(piece)

    copies = _open_copies(db)

    return {group: _sum(pieces, copies) for group, pieces in groups.items()}


def _pieces(db: Session, recording_ids: Collection[UUID]) -> list[_Piece]:
    """Only recordings with a file that is still there; an offline file is."""
    if not recording_ids:
        return []

    hidden = func.bool_and(Entry.hidden_at.is_not(None) | Source.removed_at.is_not(None))
    rows = db.execute(
        select(
            Rendition.recording_id,
            Rendition.alignment == "rejected",
            Rendition.home_recording_id.is_(None),
            MediaProbe.duration_ms,
            hidden,
        )
        .join(Entry, Entry.content_id == Rendition.content_id)
        .join(Source, Source.id == Entry.source_id)
        .outerjoin(MediaProbe, MediaProbe.content_id == Rendition.content_id)
        .where(Entry.presence == "present", Rendition.link_state == "accepted")
        .group_by(Rendition.id, MediaProbe.duration_ms)
    )
    wanted = set(recording_ids)
    pieces: list[_Piece] = []
    versions: dict[UUID, list[tuple[bool, int | None, bool]]] = defaultdict(list)

    for recording_id, is_different, is_original, duration_ms, is_hidden in rows:
        if recording_id not in wanted:
            continue

        if is_different:
            pieces.append(_Piece(recording_id, duration_ms, is_hidden, is_recording=False))
        else:
            versions[recording_id].append((is_original, duration_ms, is_hidden))

    for recording_id, found in versions.items():
        # The original's length when it is there and known, otherwise that of the longest copy.
        _, duration_ms, _ = max(found, key=lambda item: (item[1] is not None, item[0], item[1] or 0))
        all_hidden = all(is_hidden for _, _, is_hidden in found)
        pieces.append(_Piece(recording_id, duration_ms, all_hidden, is_recording=True))

    return pieces


def _open_copies(db: Session) -> list[tuple[UUID, UUID]]:
    """Pairs of recordings that may be one: (original, copy)."""
    recording_of = dict(db.execute(select(Rendition.content_id, Rendition.recording_id)).all())
    pairs = db.execute(
        select(CopyCandidate.content_id, CopyCandidate.other_content_id).where(
            CopyCandidate.state == "suggested", CopyCandidate.relation == "same_timeline"
        )
    )

    return [
        (recording_of[original], recording_of[copy])
        for original, copy in pairs
        if original in recording_of and copy in recording_of and recording_of[original] != recording_of[copy]
    ]


def _sum(pieces: list[_Piece], open_copies: list[tuple[UUID, UUID]]) -> RecordedTime:
    lengths = {piece.recording_id: piece.duration_ms or 0 for piece in pieces if piece.is_recording}
    maybe_twice: dict[UUID, int] = {}

    # Per copy, not per pair: it can be a second version of one recording only.
    for original, copy in open_copies:
        if original in lengths and copy in lengths:
            shared = min(lengths[original], lengths[copy])
            maybe_twice[copy] = max(maybe_twice.get(copy, 0), shared)

    different = sum(piece.duration_ms or 0 for piece in pieces if not piece.is_recording)

    return RecordedTime(
        total_ms=sum(piece.duration_ms or 0 for piece in pieces),
        maybe_twice_ms=sum(maybe_twice.values()) + different,
        hidden_ms=sum(piece.duration_ms or 0 for piece in pieces if piece.hidden),
        recordings=len(lengths),
        unknown_length=sum(piece.duration_ms is None for piece in pieces if piece.is_recording),
    )
