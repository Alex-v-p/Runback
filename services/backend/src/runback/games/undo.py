"""Undoing the decisions of this package, for the history.

The history compares the present values of an event's fields with the recorded ones and refuses when they
differ. What follows from the restored values is worked out once, just before the commit.

The rule for the owner's grouping: an undo only gives a place back that the undone decision itself changed,
and that no later decision touched. Every other place stays as it is now, also when its recording has
another game than its playthrough after the undo. When a place cannot be given back, or a later one would
get lost, the whole undo is refused and nothing changes. `_refuse_to_lose_places` is the only place that
decides about this, and nothing in this module takes a recording out of a playthrough by itself.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import ColumnElement, and_, or_, select, tuple_
from sqlalchemy import event as orm_events
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import APP
from runback.activity.undo import changed_field
from runback.core.db import Base
from runback.core.errors import Conflict
from runback.core.names import name_key
from runback.games.changes import (
    ACTIVE,
    EARLIER_CHECK,
    EXISTS,
    OWN_PLACE,
    ROW_TYPES,
    TYPE_NAMES,
    read_field,
    write_field,
)
from runback.games.decisions import CorrectionTarget, covered_files, recording_label
from runback.games.models import (
    CompanionLink,
    DismissedSuggestion,
    Game,
    GameAlias,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.games.pairs import check_alignment
from runback.games.refresh import lock_library, refresh_library
from runback.games.titlebook import TitleBook
from runback.sources.models import Entry

# Keys of `Session.info`, for the work that waits for the commit.
IS_LISTENING = "games_undo_listening"
RESTORED = "games_undo_restored"


# A row, by type and id, and the name of one of its fields.
type Field = tuple[str, str, str]

# What decides which game a recording has, next to the names of its folders.
GAME_FIELDS = {
    ("game", "merged_into_id"),
    ("game_alias", EXISTS),
    ("game_alias", "state"),
    ("game_rule", ACTIVE),
    ("rendition", "recording_id"),
}


@dataclass
class Restored:
    """What was undone in this transaction, as far as something else follows from it."""

    # The oldest undone decision: for a part, the whole decision.
    oldest: ActivityEvent
    # Contents that went to another recording.
    contents: set[UUID] = field(default_factory=set)
    # Recordings whose place was put back, with the playthrough they were in before the undo.
    placed: dict[UUID, UUID | None] = field(default_factory=dict)
    # Recordings that became one of their own again, and those that became part of another one again.
    separated: set[UUID] = field(default_factory=set)
    joined: set[UUID] = field(default_factory=set)
    # Playthroughs that are in use or out of use again.
    playthroughs: set[UUID] = field(default_factory=set)


def current_values(db: Session, event: ActivityEvent, *, lock: bool = True) -> Mapping[str, Any] | None:
    """What the changed fields hold now, or None when a row is gone. `lock`: nothing may change them
    until the transaction ends.
    """
    if lock:
        lock_library(db)

    values: dict[str, Any] = {}

    for name in event.changes or {}:
        row_type, row_id, field_name = _parse(event, name)
        row = _find(db, row_type, row_id, lock=lock)

        if field_name == EXISTS:
            values[name] = row is not None
        elif row is None:
            return None
        else:
            values[name] = read_field(row, field_name)

            # Without the row, newer decisions would lead to something that is gone.
            if field_name == ACTIVE and values[name] and _used_elsewhere(db, row, event):
                values[name] = "in use"

            # As a suggestion again, its other recordings lose their numbers: newer ones would come first.
            if (
                isinstance(row, Playthrough)
                and field_name == "origin"
                and values[name] == "owner"
                and _has_other_placements(db, row, event)
            ):
                values[name] = "in use"

    return values


def restore_values(db: Session, event: ActivityEvent, values: Mapping[str, Any]) -> None:
    """Puts the values back."""
    whole = db.get_one(ActivityEvent, event.parent_event_id) if event.parent_event_id else event
    restored: Restored | None = db.info.get(RESTORED)

    if restored is None:
        restored = db.info[RESTORED] = Restored(whole)

    restored.oldest = min(restored.oldest, whole, key=lambda item: (item.occurred_at, item.id))

    # The result of a check goes last: moving a copy to another recording clears it.
    for name, value in sorted(values.items(), key=lambda item: item[0].endswith(EARLIER_CHECK)):
        row_type, row_id, field_name = _parse(event, name)
        row = _find(db, row_type, row_id)

        if field_name == EXISTS:
            if value and row is None and row_type == "dismissed_suggestion":
                db.add(DismissedSuggestion(key=row_id))
            elif not value and row is not None:
                db.delete(row)
        elif row is not None:
            if isinstance(row, Recording) and field_name == OWN_PLACE:
                restored.placed.setdefault(row.id, row.playthrough_id)
            elif isinstance(row, Recording) and field_name == "merged_into_id":
                (restored.separated if value is None else restored.joined).add(row.id)

            write_field(row, field_name, _from_json(row, field_name, value))

            if isinstance(row, Rendition):
                restored.contents.add(row.content_id)
            elif isinstance(row, Playthrough) and field_name == ACTIVE:
                restored.playthroughs.add(row.id)

    db.flush()

    # Once per session: SQLAlchemy ignores a second registration of the same function.
    if not db.info.get(IS_LISTENING):
        db.info[IS_LISTENING] = True
        orm_events.listen(db, "before_commit", _finish_before_commit)


def _finish_before_commit(db: Session) -> None:
    restored: Restored | None = db.info.pop(RESTORED, None)

    if restored is None:
        return

    refresh_library(db)
    _refuse_to_lose_places(db, restored)

    unchecked = select(Rendition.content_id).where(
        Rendition.content_id.in_(restored.contents),
        Rendition.home_recording_id.is_not(None),
        Rendition.evidence.is_(None),
    )

    # Last: queuing holds a lock on the job until the transaction ends.
    for content_id in db.scalars(unchecked.order_by(Rendition.content_id)).all():
        check_alignment(db, content_id, actor=APP)


# ---------------------------------------------------------------- the owner's grouping


def _refuse_to_lose_places(db: Session, restored: Restored) -> None:
    """Enforces the rule at the top of this module, on the library as it is after the undo."""
    for playthrough_id in sorted(restored.playthroughs):
        playthrough = db.get_one(Playthrough, playthrough_id)

        if playthrough.removed_at is not None and db.scalar(
            select(Recording.id).where(_placed_by_owner_in(playthrough)).limit(1)
        ):
            raise Conflict(
                f"“{playthrough.title}” still holds recordings. Take those out first, or undo the whole"
                " decision.",
                code="undo_playthrough_in_use",
            )

    rows = [db.get_one(Recording, item) for item in sorted(restored.placed.keys() | restored.separated)]
    returned = [
        recording
        for recording in rows
        if recording.merged_into_id is None
        and recording.playthrough_origin == "owner"
        and recording.playthrough_id is not None
        # Another number within the same playthrough always fits.
        and (recording.id in restored.separated or recording.playthrough_id != restored.placed[recording.id])
    ]

    if not returned and not restored.joined:
        return

    earlier_values = _changed_since(db, restored.oldest)

    # As a part of another recording, it is no longer shown in its own place.
    for recording_id in sorted(restored.joined):
        recording = db.get_one(Recording, recording_id)

        if ("recording", str(recording_id), OWN_PLACE) in earlier_values:
            raise Conflict(
                f"You changed the playthrough of “{recording_label(db, recording)}” afterwards, and this"
                " would undo that as well. Undo the newer change first.",
                code="undo_changed_since",
            )

    titles = TitleBook(db)

    for recording in returned:
        playthrough = db.get_one(Playthrough, recording.playthrough_id)
        # Only a renamed folder can make them differ without a decision, and that is no reason to refuse.
        has_other_game = recording.game_id is not None and recording.game_id != playthrough.game_id

        if playthrough.removed_at is not None or (
            has_other_game and _is_explained(db, recording, playthrough, earlier_values, titles)
        ):
            raise Conflict(
                f"“{recording_label(db, recording)}” cannot go back to “{playthrough.title}”: its game or"
                " that playthrough changed as well. Undo that change first, or this whole decision.",
                code="undo_place_does_not_fit",
            )


def _changed_since(db: Session, decision: ActivityEvent) -> dict[Field, Any]:
    """Places, and what decides about games: the fields that differ from just before this decision, with
    the value they had then. What was changed and put back does not differ, however that came about.
    """
    earlier: dict[Field, Any] = {}
    events = db.scalars(
        select(ActivityEvent)
        .where(
            tuple_(ActivityEvent.occurred_at, ActivityEvent.id) >= (decision.occurred_at, decision.id),
            ActivityEvent.outcome == "succeeded",
            ActivityEvent.changes.is_not(None),
        )
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    )

    for event in events:
        for name, change in (event.changes or {}).items():
            changed = _parse(event, name)
            row_type, _, field_name = changed

            if (row_type, field_name) in GAME_FIELDS or (row_type, field_name) == ("recording", OWN_PLACE):
                earlier.setdefault(changed, change["before"])

    return {changed: before for changed, before in earlier.items() if _present_value(db, changed) != before}


def _present_value(db: Session, changed: Field) -> Any:
    row_type, row_id, field_name = changed
    row = db.get(ROW_TYPES[row_type], UUID(row_id))

    if field_name == EXISTS:
        return row is not None

    return None if row is None else to_jsonable_python(read_field(row, field_name))


def _is_explained(
    db: Session,
    recording: Recording,
    playthrough: Playthrough,
    earlier_values: Mapping[Field, Any],
    titles: TitleBook,
) -> bool:
    """Whether one of these changes made the game of the recording differ from its playthrough's."""
    both = {recording.game_id, titles.final_id(playthrough.game_id)}
    files = {
        entry.id: entry
        for entry in db.scalars(
            select(Entry)
            .join(Rendition, Rendition.content_id == Entry.content_id)
            .where(Rendition.recording_id == recording.id, Entry.kind == "file")
        )
    }
    folder_keys = {name_key(name) for entry in files.values() for name in entry.relative_path.split("/")[:-1]}

    for (row_type, row_id, field_name), before in earlier_values.items():
        if row_type == "game":
            game = db.get_one(Game, UUID(row_id))

            if game.merged_into_id is None:
                # Taken apart again: one has the recording and the other the playthrough.
                explains = both <= {game.id, titles.final_id(UUID(before))}
            else:
                explains = game.title_key in folder_keys and titles.final_id(game.id) in both
        elif row_type == "game_alias":
            alias = db.get(GameAlias, UUID(row_id))
            # Without the row its name is not known any more, so any name that was taken away counts.
            explains = alias is None or (
                alias.alias_key in folder_keys and titles.final_id(alias.game_id) in both
            )
        elif row_type == "game_rule":
            rule = db.get_one(GameRule, UUID(row_id))
            # A correction that ended had given the recording the game of the playthrough.
            game_id = recording.game_id if rule.revoked_at is None else playthrough.game_id
            explains = titles.final_id(rule.game_id) == titles.final_id(
                game_id
            ) and not files.keys().isdisjoint(covered_files(db, _target_of(rule)))
        elif field_name == "recording_id":
            version = db.get_one(Rendition, UUID(row_id))
            explains = str(recording.id) in (before, str(version.recording_id))
        else:
            explains = False

        if explains:
            return True

    return False


def _target_of(rule: GameRule) -> CorrectionTarget:
    target_id = rule.recording_id if rule.scope == "recording" else rule.entry_id

    return CorrectionTarget(
        rule.scope,
        ids=() if target_id is None else (target_id,),
        pattern=rule.pattern,
        source_id=rule.source_id if rule.scope == "pattern" else None,
    )


# ---------------------------------------------------------------- rows in use


def _has_other_placements(db: Session, playthrough: Playthrough, event: ActivityEvent) -> bool:
    """Whether the owner put recordings in this playthrough outside this decision."""
    return _is_used_by(db, event, [(Recording, _placed_by_owner_in(playthrough))])


def _placed_by_owner_in(playthrough: Playthrough) -> ColumnElement[bool]:
    return and_(
        Recording.playthrough_id == playthrough.id,
        Recording.playthrough_origin == "owner",
        Recording.merged_into_id.is_(None),
    )


def _used_elsewhere(db: Session, row: Base, event: ActivityEvent) -> bool:
    """Whether something the owner decided outside this decision refers to a game or playthrough."""
    uses: list[tuple[Any, Any]]

    if isinstance(row, Game):
        uses = [
            (GameRule, (GameRule.game_id == row.id) & GameRule.revoked_at.is_(None)),
            (Game, Game.merged_into_id == row.id),
            (
                GameAlias,
                (GameAlias.game_id == row.id)
                & (GameAlias.origin == "owner")
                & (GameAlias.state == "accepted"),
            ),
            (CompanionLink, (CompanionLink.game_id == row.id) & (CompanionLink.state == "accepted")),
            (
                Playthrough,
                (Playthrough.game_id == row.id)
                & (Playthrough.origin == "owner")
                & Playthrough.removed_at.is_(None),
            ),
        ]
    elif isinstance(row, Playthrough):
        uses = [
            (Recording, _placed_by_owner_in(row)),
            (CompanionLink, (CompanionLink.playthrough_id == row.id) & (CompanionLink.state == "accepted")),
        ]
    else:
        return False

    return _is_used_by(db, event, uses)


def _is_used_by(db: Session, event: ActivityEvent, uses: Sequence[tuple[Any, Any]]) -> bool:
    """Whether a row that meets one of these conditions was not changed by this decision."""
    own_rows = _rows_of_decision(db, event)

    return any(
        (TYPE_NAMES[model], str(row_id)) not in own_rows
        for model, condition in uses
        for row_id in db.scalars(select(model.id).where(condition))
    )


def _rows_of_decision(db: Session, event: ActivityEvent) -> set[tuple[str, str]]:
    """The rows that the decision changed, in all of its parts."""
    whole_id = event.parent_event_id or event.id
    items = db.scalars(
        select(ActivityEvent).where(
            or_(ActivityEvent.id == whole_id, ActivityEvent.parent_event_id == whole_id)
        )
    )

    return {_parse(item, name)[:2] for item in items for name in item.changes or {}}


def _parse(event: ActivityEvent, name: str) -> Field:
    row_type, row_id, field_name = changed_field(event, name)

    return row_type, row_id or "", field_name


def _find(db: Session, row_type: str, row_id: str, *, lock: bool = True) -> Any:
    model = ROW_TYPES[row_type]
    key = row_id if model is DismissedSuggestion else UUID(row_id)

    return db.get(model, key, populate_existing=True, with_for_update=lock or None)


def _from_json(row: Base, name: str, value: Any) -> Any:
    column = type(row).__table__.columns.get(name)

    # Fields that are not a column hold plain JSON.
    if value is None or column is None:
        return value

    python_type = column.type.python_type

    if python_type is UUID:
        return UUID(value)

    if python_type is datetime:
        return datetime.fromisoformat(value)

    return value
