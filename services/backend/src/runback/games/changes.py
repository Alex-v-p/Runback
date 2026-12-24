"""Applying owner decisions so that each can be shown in the history and undone later.

A decision changes rows through a `ChangeSet`, which remembers the value before and after. The history
event stores them as `{"field": {"before": .., "after": ..}}`; a field of another row than the event's own
target is written as `recording:<id>.title`. Undo (games/undo.py) puts the earlier values back. It waits
for a newer change to a rule, and leaves a place in a playthrough that changed since.

Values that `refresh_library` works out are never part of a change: they may differ after the next scan,
and that must not stand in the way of undo. Dates and playthroughs hold either the owner's answer or a
suggestion in the same columns, so they are changed through `own_date` and `own_place`, which are None
while a suggestion applies.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.context import contexts_of, recording_names
from runback.activity.models import ActivityEvent, Mark, Outcome
from runback.activity.service import Actor, record
from runback.core import clock
from runback.core.db import Base, Json
from runback.core.names import name_key
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
    DatePrecision,
    DismissedSuggestion,
    Game,
    GameAlias,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)

EVENT_SOURCE = "library"
# Half of what one event may hold: `activity.safety.MAX_JSON_BYTES`.
MAX_BYTES_OF_NAMES = 64 * 1024

ROW_TYPES: dict[str, type[Base]] = {
    "game": Game,
    "game_alias": GameAlias,
    "game_rule": GameRule,
    "playthrough": Playthrough,
    "recording": Recording,
    "rendition": Rendition,
    "copy_candidate": CopyCandidate,
    "companion_link": CompanionLink,
    "dismissed_suggestion": DismissedSuggestion,
}
TYPE_NAMES = {model: name for name, model in ROW_TYPES.items()}

# Not columns. "active" is whether the row is in use: rows that others refer to are never deleted.
# "exists" is whether there is a row at all.
ACTIVE = "active"
EXISTS = "exists"
INACTIVE_COLUMNS: dict[type[Base], str] = {
    Game: "removed_at",
    Playthrough: "removed_at",
    GameRule: "revoked_at",
}

# Not columns either: the owner's own answer, ready for JSON, or None when the owner gave none.
OWN_DATE = "own_date"
OWN_PLACE = "own_place"
# Columns that go along with the date: writing `own_date` changes them as well.
DATE_ANSWER_FIELDS = ("date_answer", "date_answered_at")
# The result of comparing a copy with its original. It is lost when the copy moves to another recording,
# so the move keeps the earlier one for undo. Always read as None: a newer check does not block undo.
EARLIER_CHECK = "earlier_check"
# Where recordings were that a decision took from there, when no other field tells: on a recording that was
# only suggested for a playthrough or that became a copy, or on the suggested playthrough that they left.
# Undo only uses it to tell whether they are back, so it is always read as None as well.
EARLIER_PLAYTHROUGH = "earlier_playthrough"
EARLIER_MEMBERS = "earlier_members"
NOTES_FOR_UNDO = {EARLIER_CHECK, EARLIER_PLAYTHROUGH, EARLIER_MEMBERS}


@dataclass(frozen=True)
class FieldChange:
    row_type: str
    row_id: str
    name: str
    before: Any
    after: Any


@dataclass
class ChangeSet:
    db: Session
    fields: list[FieldChange] = field(default_factory=list)

    def set(self, row: Base, **values: Any) -> bool:
        """Sets the columns that differ and says whether anything did."""
        names = list(values)

        if OWN_DATE in values:
            names += [name for name in DATE_ANSWER_FIELDS if name not in values]

        # All of them before the first is written: writing one field can change another, and undo needs what
        # was really there.
        earlier = {name: read_field(row, name) for name in names}

        for name, value in values.items():
            if read_field(row, name) == value:
                continue

            if isinstance(row, Rendition) and name == "recording_id":
                self._add(row, EARLIER_CHECK, check_result(row), None)

            if isinstance(row, Recording) and earlier[name] is None and name in (OWN_PLACE, "merged_into_id"):
                self._add(row, EARLIER_PLAYTHROUGH, row.playthrough_id, None)

            write_field(row, name, value)

        changed = False

        for name, before in earlier.items():
            after = read_field(row, name)

            if after != before:
                self._add(row, name, before, after)
                changed = True

        return changed

    def add(self, row: Base) -> None:
        """A new row. Undo puts it out of use, or deletes it when nothing can refer to it."""
        self.db.add(row)
        self.db.flush()
        name = ACTIVE if type(row) in INACTIVE_COLUMNS else EXISTS
        self._add(row, name, False, True)

    def note_added(self, row: Base) -> None:
        """For a row that the refresh made as a direct result of this decision."""
        self._add(row, ACTIVE, False, True)

    def deactivate(self, row: Base) -> None:
        if getattr(row, INACTIVE_COLUMNS[type(row)]) is None:
            write_field(row, ACTIVE, False)
            self._add(row, ACTIVE, True, False)

    def delete(self, row: DismissedSuggestion) -> None:
        self._add(row, EXISTS, True, False)
        self.db.delete(row)

    def note_members(self, playthrough: Playthrough, recording_ids: Iterable[UUID]) -> None:
        """Recordings that this decision took out of a suggested playthrough."""
        self._add(playthrough, EARLIER_MEMBERS, sorted(recording_ids), None)

    def note_game(self, playthrough: Playthrough, earlier_game_id: UUID) -> None:
        """A suggested playthrough that followed its folder to another game because of this decision."""
        self._add(playthrough, "game_id", earlier_game_id, playthrough.game_id)

    def _add(self, row: Base, name: str, before: Any, after: Any) -> None:
        self.fields.append(FieldChange(TYPE_NAMES[type(row)], row_id(row), name, before, after))

    def as_json(self, target_type: str, target_id: UUID | str | None) -> Json | None:
        merged: dict[str, dict[str, Any]] = {}

        for change in self.fields:
            own = change.row_type == target_type and change.row_id == str(target_id)
            name = change.name if own else f"{change.row_type}:{change.row_id}.{change.name}"
            entry = merged.setdefault(name, {"before": change.before, "after": change.after})
            # The same field twice in one decision: from the first value to the last.
            entry["after"] = change.after

        kept = {name: entry for name, entry in merged.items() if entry["before"] != entry["after"]}
        data: Json = to_jsonable_python(kept)

        return data or None


@dataclass(frozen=True)
class Part:
    """One item of a decision about several items; its own line below the event."""

    target_type: str
    target_id: UUID | str
    target_label: str | None
    summary: str
    changes: ChangeSet
    # "rejected" for the owner's no.
    outcome: Outcome = "succeeded"
    # What the sentence needs besides the changes, such as the game it had before.
    facts: Json = field(default_factory=dict)
    # The games it was in before this decision, so that the event is also found with those.
    earlier_game_ids: tuple[UUID, ...] = ()
    marks: tuple[Mark, ...] = ()


def save_event(
    db: Session,
    *,
    actor: Actor,
    action: str,
    target_type: str,
    target_id: UUID | str | None,
    target_label: str | None,
    summary: str,
    changes: ChangeSet | None = None,
    parts: Iterable[Part] = (),
    outcome: Outcome = "succeeded",
    facts: Json | None = None,
    marks: Collection[Mark] = (),
) -> ActivityEvent:
    """One event per decision. With a single part, that part is the event.

    Call it after the decision was carried out: the events keep the names of that moment.
    """
    parts = list(parts)
    facts = facts or {}
    earlier_game_ids: tuple[UUID, ...] = tuple(
        dict.fromkeys(game_id for part in parts for game_id in part.earlier_game_ids)
    )

    if len(parts) == 1 and (changes is None or not changes.fields):
        only = parts[0]
        parts = []
        target_type, target_id, target_label = only.target_type, only.target_id, only.target_label
        summary, changes = only.summary, only.changes
        outcome = only.outcome
        facts = {**facts, **only.facts}
        marks = {*marks, *only.marks}

    names = _names_of_then(db, [*([changes] if changes else []), *(part.changes for part in parts)])
    earlier_games = _named_games(db, earlier_game_ids)
    contexts = contexts_of(
        db,
        [
            (kind, str(item))
            for kind, item in [
                (target_type, target_id),
                *((part.target_type, part.target_id) for part in parts),
            ]
            if item is not None
        ],
    )

    def context_with(kind: str, item: UUID | str | None, games: Sequence[UUID]) -> Json:
        context = dict(contexts.get((kind, str(item)), {}))
        found = [earlier_games[game_id] for game_id in games if game_id in earlier_games]

        return {**context, "earlier_games": found} if found else context

    event = record(
        db,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        summary=summary,
        changes=changes.as_json(target_type, target_id) if changes else None,
        source=EVENT_SOURCE,
        outcome=outcome,
        context=context_with(target_type, target_id, earlier_game_ids) or None,
        facts=_with_names(facts, changes, names),
        marks=marks,
    )

    for part in parts:
        record(
            db,
            actor=actor,
            action=action,
            target_type=part.target_type,
            target_id=part.target_id,
            target_label=part.target_label,
            summary=part.summary,
            changes=part.changes.as_json(part.target_type, part.target_id),
            source=EVENT_SOURCE,
            parent_event_id=event.id,
            outcome=part.outcome,
            context=context_with(part.target_type, part.target_id, part.earlier_game_ids) or None,
            facts=_with_names(part.facts, part.changes, names),
            marks=part.marks,
        )

    return event


# ---------------------------------------------------------------- the names in a change


def _names_of_then(db: Session, change_sets: Iterable[ChangeSet]) -> dict[str, str]:
    """The names of all games, playthroughs and recordings in these changes: `{"game:<id>": "Terraria"}`."""
    ids: dict[str, set[UUID]] = {"game": set(), "playthrough": set(), "recording": set()}

    for change_set in change_sets:
        for kind, item_id in _named_rows(change_set):
            ids[kind].add(item_id)

    names = {
        f"game:{item_id}": title
        for item_id, title in db.execute(select(Game.id, Game.title).where(Game.id.in_(ids["game"])))
    }
    names |= {
        f"playthrough:{item_id}": title
        for item_id, title in db.execute(
            select(Playthrough.id, Playthrough.title).where(Playthrough.id.in_(ids["playthrough"]))
        )
    }
    names |= {f"recording:{item}": name for item, name in recording_names(db, ids["recording"]).items()}

    return names


def _named_rows(changes: ChangeSet) -> set[tuple[str, UUID]]:
    """The games, playthroughs and recordings that these changes are about or lead to."""
    found: set[tuple[str, UUID]] = set()

    for change in changes.fields:
        if change.row_type in ("game", "playthrough", "recording"):
            found.add((change.row_type, UUID(change.row_id)))

        for value in (change.before, change.after):
            if value is None:
                continue

            if change.name == "game_id":
                found.add(("game", value))
            elif change.name == "merged_into_id":
                found.add((change.row_type, value))
            elif change.name in ("recording_id", "home_recording_id"):
                found.add(("recording", value))
            elif change.name in ("playthrough_id", EARLIER_PLAYTHROUGH):
                found.add(("playthrough", value))
            elif change.name == OWN_PLACE and value["playthrough_id"] is not None:
                found.add(("playthrough", UUID(value["playthrough_id"])))
            elif change.name == EARLIER_MEMBERS:
                found |= {("recording", item) for item in value}

    return found


def _with_names(facts: Json, changes: ChangeSet | None, names: Mapping[str, str]) -> Json | None:
    keys = {f"{kind}:{item_id}" for kind, item_id in _named_rows(changes)} if changes else set()
    own: dict[str, str] = {}
    room = MAX_BYTES_OF_NAMES

    # Games and playthroughs come first in this order. A name that does not fit is left out: the decision
    # must not fail because its history would be too large.
    for key in sorted(keys & names.keys()):
        room -= len(key) + len(names[key].encode("utf-8", "replace"))

        if room < 0:
            break

        own[key] = names[key]

    return ({**facts, "names": own} if own else facts) or None


def _named_games(db: Session, game_ids: Collection[UUID]) -> dict[UUID, Json]:
    rows = db.execute(select(Game.id, Game.title).where(Game.id.in_(game_ids)))

    return {game_id: {"id": str(game_id), "name": title} for game_id, title in rows}


# ---------------------------------------------------------------- fields


def read_field(row: Base, name: str) -> Any:
    if name == ACTIVE:
        return getattr(row, INACTIVE_COLUMNS[type(row)]) is None

    if name in NOTES_FOR_UNDO:
        return None

    if isinstance(row, Recording) and name == OWN_DATE:
        return _own_date(row)

    if isinstance(row, Recording) and name == OWN_PLACE:
        return _own_place(row)

    return getattr(row, name)


def write_field(row: Base, name: str, value: Any) -> None:
    if name == ACTIVE:
        setattr(row, INACTIVE_COLUMNS[type(row)], None if value else clock.now())

        # In use again, so there is no reason left why it went.
        if isinstance(row, Playthrough) and value:
            row.closed_reason = None
            row.forwards_to_id = None
    elif isinstance(row, Rendition) and name == "recording_id":
        place_rendition(row, value)
    elif isinstance(row, Rendition) and name == EARLIER_CHECK:
        restore_check(row, value)
    elif isinstance(row, Recording) and name == OWN_DATE:
        _set_own_date(row, value)
    elif isinstance(row, Recording) and name == OWN_PLACE:
        _set_own_place(row, value)
    elif isinstance(row, Recording) and name in DATE_ANSWER_FIELDS and row.recorded_origin != "owner":
        # Older events hold an answer from before the owner gave any date. Undo of those must not bring it
        # back. The date itself is always written first, because `changes` keeps shorter names first.
        setattr(row, name, None)
    else:
        setattr(row, name, value)

        if isinstance(row, Game) and name == "title":
            row.title_key = name_key(value)


def own_date(value: datetime | None, precision: DatePrecision | None) -> Json:
    """Without a value: the owner says that the date is unknown."""
    return {"local": None if value is None else value.isoformat(), "precision": precision}


def own_place(playthrough_id: UUID | None, position: int | None) -> Json:
    """Without a playthrough: the owner took the recording out, so it must not be suggested for one."""
    return {
        "playthrough_id": None if playthrough_id is None else str(playthrough_id),
        "position": position,
    }


def _own_date(recording: Recording) -> Json | None:
    if recording.recorded_origin != "owner":
        return None

    return own_date(recording.recorded_local, recording.recorded_precision)


def _set_own_date(recording: Recording, value: Json | None) -> None:
    local = value["local"] if value else None
    recording.recorded_local = None if local is None else datetime.fromisoformat(local)
    recording.recorded_precision = value["precision"] if value else None
    recording.recorded_origin = "owner" if value else None

    # Whoever knows more than "chosen" says so afterwards.
    if value is None:
        recording.date_answer = None
        recording.date_answered_at = None
    elif recording.date_answer is None:
        recording.date_answer = "chosen"
        recording.date_answered_at = clock.now()


def _own_place(recording: Recording) -> Json | None:
    if recording.playthrough_origin != "owner":
        return None

    return own_place(recording.playthrough_id, recording.position)


def _set_own_place(recording: Recording, value: Json | None) -> None:
    playthrough_id = value["playthrough_id"] if value else None
    recording.playthrough_id = None if playthrough_id is None else UUID(playthrough_id)
    recording.position = value["position"] if value else None
    recording.playthrough_origin = "owner" if value else None


def place_rendition(rendition: Rendition, recording_id: UUID) -> None:
    """Shows this content under a recording. Under its own it is the original again, at offset 0."""
    home_id = rendition.home_recording_id or rendition.recording_id
    rendition.recording_id = recording_id

    if recording_id == home_id:
        rendition.home_recording_id = None
        rendition.role = "original"
        rendition.offset_ms = 0
        rendition.alignment = "verified"
    else:
        rendition.home_recording_id = home_id
        rendition.role = "copy"
        rendition.offset_ms = None
        rendition.alignment = "unverified"

    rendition.evidence = None


def check_result(rendition: Rendition) -> Json | None:
    """How a copy compares with its original. None for an original, and before the first check."""
    if rendition.home_recording_id is None or rendition.evidence is None:
        return None

    return {
        "alignment": rendition.alignment,
        "offset_ms": rendition.offset_ms,
        "evidence": rendition.evidence,
    }


def restore_check(rendition: Rendition, result: Json | None) -> None:
    if result is not None:
        rendition.alignment = result["alignment"]
        rendition.offset_ms = result["offset_ms"]
        rendition.evidence = result["evidence"]


def row_id(row: Base) -> str:
    return row.key if isinstance(row, DismissedSuggestion) else str(getattr(row, "id"))  # noqa: B009
