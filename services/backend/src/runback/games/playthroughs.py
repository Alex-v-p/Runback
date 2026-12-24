"""Grouping recordings into playthroughs, their order, their dates and their own titles.

All of it is app data: no file or folder is moved or renamed.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from runback.activity.service import Actor
from runback.core import clock
from runback.core.errors import Conflict, InvalidRequest, NotFound
from runback.core.names import natural_sort_key
from runback.core.pagination import CursorValue
from runback.games.answers import answer_about_date
from runback.games.changes import OWN_DATE, OWN_PLACE, ChangeSet, Part, own_date, own_place, save_event
from runback.games.decisions import (
    MAX_BULK_ITEMS,
    Saved,
    live_game,
    recording_label,
    resolve_recording,
)
from runback.games.models import DatePrecision, Playthrough, Recording
from runback.games.refresh import lock_library, refresh_library

# How many of year, month, day, hour, minute and second are known.
KNOWN_PARTS: dict[DatePrecision, int] = {"year": 1, "month": 2, "day": 3, "minute": 5, "second": 6}


@dataclass(frozen=True)
class PlaythroughPlan:
    # None makes a new one.
    id: UUID | None
    title: str
    recording_ids: tuple[UUID, ...]


def get_playthrough(db: Session, playthrough_id: UUID) -> Playthrough:
    playthrough = db.get(Playthrough, playthrough_id)

    if playthrough is None or playthrough.removed_at is not None:
        raise NotFound("This playthrough does not exist.", code="playthrough_not_found")

    return playthrough


def playthroughs_of(db: Session, game_id: UUID) -> list[Playthrough]:
    query = select(Playthrough).where(Playthrough.game_id == game_id, Playthrough.removed_at.is_(None))

    return list(db.scalars(query.order_by(Playthrough.position, Playthrough.id)))


def organisation_revision(db: Session, game_id: UUID) -> str:
    """Changes whenever the grouping, order or names of this game's playthroughs change."""
    playthroughs = [(str(item.id), item.title, item.position) for item in playthroughs_of(db, game_id)]
    recordings = [
        (str(recording.id), str(recording.playthrough_id), recording.position)
        for recording in _recordings_of_game(db, game_id)
    ]
    text = json.dumps([playthroughs, sorted(recordings, key=lambda item: item[0])])

    return hashlib.sha256(text.encode()).hexdigest()[:32]


def save_organisation(
    db: Session,
    game_id: UUID,
    *,
    revision: str,
    playthroughs: Sequence[PlaythroughPlan],
    removed_ids: Sequence[UUID],
    ungrouped_ids: Sequence[UUID],
    actor: Actor,
) -> Saved:
    """Saves the page as one decision. Whatever it does not mention stays as it is."""
    lock_library(db)
    game = live_game(db, game_id)

    if organisation_revision(db, game.id) != revision:
        raise Conflict(
            "This was changed somewhere else. Load it again before you save.", code="organisation_changed"
        )

    known = {recording.id: recording for recording in _recordings_of_game(db, game.id)}
    placed = [
        resolve_recording(db, item).id
        for item in (*(item for plan in playthroughs for item in plan.recording_ids), *ungrouped_ids)
    ]

    if len(placed) != len(set(placed)):
        raise InvalidRequest("A recording can be in one playthrough only.", code="recording_twice")

    if not set(placed) <= known.keys():
        raise InvalidRequest("One of these recordings belongs to another game.", code="other_game")

    parts: list[Part] = []

    for position, plan in enumerate(playthroughs):
        playthrough = _save_playthrough(db, game.id, plan, position, parts)
        _place(db, playthrough, plan.recording_ids, parts)

    mentioned = set(placed)

    for removed_id in removed_ids:
        playthrough = get_playthrough(db, removed_id)
        _require_game(playthrough, game.id)
        changes = ChangeSet(db)
        changes.deactivate(playthrough)
        playthrough.closed_reason = "ungrouped"
        summary = f"“{playthrough.title}” was taken apart."
        parts.append(Part("playthrough", playthrough.id, playthrough.title, summary, changes))
        members = [
            recording.id
            for recording in known.values()
            if recording.playthrough_id == playthrough.id and recording.id not in mentioned
        ]
        _place(db, None, members, parts)

    _place(db, None, ungrouped_ids, parts)

    summary = f"Playthroughs of “{game.title}” changed: {len(parts)} changes."

    return _save(db, "playthroughs.organised", game.id, game.title, parts, actor, summary=summary)


def add_to_playthrough(
    db: Session, playthrough_id: UUID, recording_ids: Sequence[UUID], *, move: bool, actor: Actor
) -> Saved:
    """Puts recordings at the end. `move`: also those that are in another playthrough now."""
    lock_library(db)
    playthrough = get_playthrough(db, playthrough_id)
    recordings = [resolve_recording(db, item) for item in dict.fromkeys(recording_ids)]

    if not recordings or len(recordings) > MAX_BULK_ITEMS:
        raise InvalidRequest(f"Choose 1 to {MAX_BULK_ITEMS} recordings.", code="too_many_items")

    if any(recording.game_id != playthrough.game_id for recording in recordings):
        raise Conflict("Not all of these recordings belong to this game.", code="other_game")

    elsewhere = [
        recording for recording in recordings if recording.playthrough_id not in (None, playthrough.id)
    ]

    if elsewhere and not move:
        others = {
            _title_of(db, recording.playthrough_id) for recording in elsewhere if recording.playthrough_id
        }
        names = ", ".join(f"“{title}”" for title in sorted(others))
        raise Conflict(
            f"{len(elsewhere)} of these are in {names}. A recording can be in one playthrough only.",
            code="in_other_playthrough",
        )

    new = [recording.id for recording in recordings if recording.playthrough_id != playthrough.id]

    if not new:
        raise Conflict("These recordings are in this playthrough already.", code="nothing_changed")

    parts: list[Part] = []
    members = _members_in_order(db, playthrough.id)

    # Adding to a suggested playthrough confirms it.
    confirmed = ChangeSet(db)

    if confirmed.set(playthrough, origin="owner"):
        summary = f"“{playthrough.title}” was confirmed."
        parts.append(Part("playthrough", playthrough.id, playthrough.title, summary, confirmed))

    # Recordings without a position come after those with one, so the present order needs numbers first.
    if any(member.position is None for member in members):
        _place(db, playthrough, [member.id for member in members], parts)

    last = max((member.position for member in members if member.position is not None), default=-1)
    _place(db, playthrough, new, parts, first_position=last + 1)
    summary = f"{len(new)} recordings added to “{playthrough.title}”."

    return _save(
        db,
        "playthrough.recordings_added",
        playthrough.game_id,
        playthrough.title,
        parts,
        actor,
        summary=summary,
    )


def shown_order(
    position: int | None, recorded_local: datetime | None, title: str, recording_id: UUID
) -> tuple[CursorValue, ...]:
    """The owner's order first; then by date, then by name with 2 before 10."""
    return position is None, position or 0, *date_order(recorded_local, title, recording_id)


def date_order(recorded_local: datetime | None, title: str, recording_id: UUID) -> tuple[CursorValue, ...]:
    date = recorded_local.isoformat() if recorded_local else ""

    return recorded_local is None, date, natural_sort_key(title), str(recording_id)


# ---------------------------------------------------------------- one recording


def set_recording_date(
    db: Session,
    recording_id: UUID,
    value: datetime | None,
    precision: DatePrecision | None,
    *,
    actor: Actor,
) -> Saved:
    """The owner's date. Without a value the date stays unknown, whatever the names say."""
    if (value is None) != (precision is None):
        raise InvalidRequest("Give both the date and how precise it is, or neither.", code="incomplete_date")

    if value is not None and precision is not None:
        if value.tzinfo is not None:
            raise InvalidRequest("Give the local date and time without a time zone.", code="time_zone")

        known = KNOWN_PARTS[precision]
        value = datetime(
            value.year,
            value.month if known >= 2 else 1,
            value.day if known >= 3 else 1,
            value.hour if known >= 4 else 0,
            value.minute if known >= 5 else 0,
            value.second if known >= 6 else 0,
        )

    text = "unknown" if value is None else value.isoformat(sep=" ")
    evidence = resolve_recording(db, recording_id).date_evidence
    answer = answer_about_date(value, precision, evidence)

    return _change_recording(
        db,
        recording_id,
        {OWN_DATE: own_date(value, precision), "date_answer": answer, "date_answered_at": clock.now()},
        "recording.date_set",
        f"date is {text}",
        actor,
    )


def clear_recording_date(db: Session, recording_id: UUID, *, actor: Actor) -> Saved:
    """Goes back to what the names say."""
    return _change_recording(
        db, recording_id, {OWN_DATE: None}, "recording.date_cleared", "date follows its name again", actor
    )


def rename_recording(db: Session, recording_id: UUID, title: str | None, *, actor: Actor) -> Saved:
    title = " ".join(title.split()) or None if title else None

    return _change_recording(
        db,
        recording_id,
        {"title": title},
        "recording.renamed",
        f"title is “{title or 'its file name'}”",
        actor,
    )


def _change_recording(
    db: Session,
    recording_id: UUID,
    values: Mapping[str, object],
    action: str,
    summary: str,
    actor: Actor,
) -> Saved:
    lock_library(db)
    recording = resolve_recording(db, recording_id)
    label = recording_label(db, recording)
    changes = ChangeSet(db)
    changes.set(recording, **values)
    refresh_library(db)
    event = save_event(
        db,
        actor=actor,
        action=action,
        target_type="recording",
        target_id=recording.id,
        target_label=label,
        summary=f"“{label}”: the {summary}.",
        changes=changes,
    )

    return Saved(event.id)


# ---------------------------------------------------------------- helpers


def _save_playthrough(
    db: Session, game_id: UUID, plan: PlaythroughPlan, position: int, parts: list[Part]
) -> Playthrough:
    title = " ".join(plan.title.split())
    changes = ChangeSet(db)

    if not title:
        raise InvalidRequest("Give every playthrough a name.", code="empty_title")

    if plan.id is None:
        playthrough = Playthrough(game_id=game_id, title=title, position=position, origin="owner")
        changes.add(playthrough)
        summary = f"Playthrough “{title}” was made."
    else:
        playthrough = get_playthrough(db, plan.id)
        _require_game(playthrough, game_id)
        old_title = playthrough.title
        changes.set(playthrough, title=title, position=position, origin="owner")
        summary = (
            f"“{old_title}” is now called “{title}”." if title != old_title else f"“{title}” was confirmed."
        )

    if changes.fields:
        parts.append(Part("playthrough", playthrough.id, title, summary, changes))

    return playthrough


def _place(
    db: Session,
    playthrough: Playthrough | None,
    recording_ids: Sequence[UUID],
    parts: list[Part],
    first_position: int = 0,
) -> None:
    for position, recording_id in enumerate(recording_ids, start=first_position):
        recording = resolve_recording(db, recording_id)
        old_id = recording.playthrough_id
        new_id = playthrough.id if playthrough else None
        changes = ChangeSet(db)
        changes.set(recording, **{OWN_PLACE: own_place(new_id, position if playthrough else None)})

        if not changes.fields:
            continue

        label = recording_label(db, recording)
        old_title = _title_of(db, old_id) if old_id else None

        if old_id == new_id:
            summary = (
                f"“{label}” keeps its place." if new_id is None else f"“{label}” is number {position + 1}."
            )
        elif playthrough is None:
            summary = f"“{label}” was taken out of “{old_title}”."
        elif old_title is None:
            summary = f"“{label}” was added to “{playthrough.title}”."
        else:
            summary = f"“{label}” went from “{old_title}” to “{playthrough.title}”."

        parts.append(Part("recording", recording.id, label, summary, changes))


def _save(
    db: Session, action: str, game_id: UUID, label: str, parts: list[Part], actor: Actor, *, summary: str
) -> Saved:
    if not parts:
        raise Conflict("There is nothing to save.", code="nothing_changed")

    refresh_library(db)
    event = save_event(
        db,
        actor=actor,
        action=action,
        target_type="game",
        target_id=game_id,
        target_label=label,
        summary=summary,
        parts=parts,
    )

    return Saved(event.id, game_id=game_id)


def _recordings_of_game(db: Session, game_id: UUID) -> list[Recording]:
    """Also those that are in one of its playthroughs while their own game is being decided."""
    own = select(Playthrough.id).where(Playthrough.game_id == game_id, Playthrough.removed_at.is_(None))
    query = select(Recording).where(
        Recording.merged_into_id.is_(None),
        or_(Recording.game_id == game_id, Recording.playthrough_id.in_(own)),
    )

    return list(db.scalars(query))


def _members_in_order(db: Session, playthrough_id: UUID) -> list[Recording]:
    """Also hidden ones, in the order in which the playthrough is shown."""
    query = select(Recording).where(
        Recording.playthrough_id == playthrough_id, Recording.merged_into_id.is_(None)
    )

    return sorted(
        db.scalars(query),
        key=lambda item: shown_order(item.position, item.recorded_local, recording_label(db, item), item.id),
    )


def _title_of(db: Session, playthrough_id: UUID) -> str:
    playthrough = db.get(Playthrough, playthrough_id)

    return playthrough.title if playthrough else "another playthrough"


def _require_game(playthrough: Playthrough, game_id: UUID) -> None:
    if playthrough.game_id != game_id:
        raise InvalidRequest("This playthrough belongs to another game.", code="other_game")
