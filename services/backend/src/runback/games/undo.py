"""Undoing the decisions of this package, for the history.

The history compares the present values of an event's fields with the recorded ones and refuses when they
differ. What follows from the restored values is worked out once, just before the commit.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy import event as orm_events
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import APP, find_by_idempotency_key
from runback.activity.undo import UNDO_KEY_PREFIX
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
    save_event,
    write_field,
)
from runback.games.decisions import (
    Mismatch,
    leave_playthroughs,
    recording_label,
    refresh_before_decision,
    wrongly_placed,
)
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


@dataclass
class Restored:
    """What was undone in this transaction, as far as something else follows from it."""

    # When the oldest undone decision was made: for a part, the time of the whole decision.
    decided_at: datetime
    # Places that did not fit before the undo either, for example after a folder was renamed.
    known: Collection[Mismatch]
    # Contents that went to another recording.
    contents: set[UUID] = field(default_factory=set)
    # Recordings whose place was put back, with the playthrough they were in before the undo.
    placed: dict[UUID, UUID | None] = field(default_factory=dict)
    # Of those: where the undone event is a part that holds nothing but the place, with its whole decision.
    place_only: dict[UUID, UUID] = field(default_factory=dict)
    # Playthroughs that got another game, or are in use or out of use again.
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
    restored: Restored | None = db.info.get(RESTORED)
    whole = db.get_one(ActivityEvent, event.parent_event_id) if event.parent_event_id else event
    is_place_only = {_parse(event, name)[2] for name in values} == {OWN_PLACE}

    if restored is None:
        known = refresh_before_decision(db)
        restored = db.info[RESTORED] = Restored(whole.occurred_at, known)

    restored.decided_at = min(restored.decided_at, whole.occurred_at)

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

                if whole is not event and is_place_only:
                    restored.place_only[row.id] = whole.id

            write_field(row, field_name, _from_json(row, field_name, value))

            if isinstance(row, Rendition):
                restored.contents.add(row.content_id)
            elif isinstance(row, Playthrough) and field_name in ("game_id", ACTIVE):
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

    result = refresh_library(db)
    # Another number within the same playthrough is no reason to look at the game again.
    moved = {
        recording_id
        for recording_id, earlier_id in restored.placed.items()
        if db.get_one(Recording, recording_id).playthrough_id != earlier_id
    }
    misplaced = wrongly_placed(
        db, result.recordings.keys() | moved, restored.playthroughs, known=restored.known
    )
    # A place from before the undone decision is one that decision left alone, for example after a folder
    # was renamed. Taking the decision back is no reason to lose it. The same goes for a place that was put
    # back, unless the owner said since that the recording is of another game.
    leaving = _placed_since(db, misplaced, restored.decided_at) | _given_another_game(
        db, [item for item in misplaced if item.id in moved], restored.decided_at
    )
    left_out = [item for item in misplaced if item.id in leaving]
    _refuse_place_without_effect(db, left_out, restored.place_only)
    left = leave_playthroughs(db, left_out)

    if left.recording_ids:
        # The undone change is older than their grouping, so the owner has to be able to see this.
        refresh_library(db)
        save_event(
            db,
            actor=APP,
            action="playthrough.recordings_left",
            target_type="library",
            target_id=None,
            target_label=None,
            summary=f"{len(left.recording_ids)} recordings left a playthrough"
            " that they no longer belong to after an undo.",
            parts=left.parts,
        )

    unchecked = select(Rendition.content_id).where(
        Rendition.content_id.in_(restored.contents),
        Rendition.home_recording_id.is_not(None),
        Rendition.evidence.is_(None),
    )

    # Last: queuing holds a lock on the job until the transaction ends.
    for content_id in db.scalars(unchecked.order_by(Rendition.content_id)).all():
        check_alignment(db, content_id, actor=APP)


def _refuse_place_without_effect(
    db: Session, leaving: Sequence[Recording], place_only: Mapping[UUID, UUID]
) -> None:
    """A part that only holds a place cannot be undone by itself while the rest of its decision keeps the
    recording out of that playthrough. History would call it undone, and undoing the whole decision later
    would skip it.
    """
    for recording in leaving:
        whole_id = place_only.get(recording.id)

        if whole_id is None or find_by_idempotency_key(db, f"{UNDO_KEY_PREFIX}{whole_id}") is not None:
            continue

        playthrough = db.get_one(Playthrough, recording.playthrough_id)
        raise Conflict(
            f"“{recording_label(db, recording)}” cannot go back to “{playthrough.title}”: its game or that"
            " playthrough changed as well. Undo that change first, or this whole decision.",
            code="undo_place_does_not_fit",
        )


def _placed_since(db: Session, recordings: Sequence[Recording], moment: datetime) -> set[UUID]:
    """The recordings that a decision after this moment put in their playthrough, and that were not in it
    at that moment. Another order, or a decision that was undone, does not count.
    """
    if not recordings:
        return set()

    versions = {recording.id: [recording, *_joined_recordings(db, recording)] for recording in recordings}
    rows = {row.id: row for found in versions.values() for row in found}
    names = [f"recording:{row_id}.{name}" for row_id in rows for name in (OWN_PLACE, "merged_into_id")]
    events = db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.occurred_at > moment,
            ActivityEvent.outcome == "succeeded",
            or_(
                ActivityEvent.changes.has_any(array(names)),
                and_(
                    ActivityEvent.target_type == "recording",
                    ActivityEvent.target_id.in_([str(row_id) for row_id in rows]),
                    ActivityEvent.changes.has_any(array([OWN_PLACE, "merged_into_id"])),
                ),
            ),
        )
        .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
    ).all()
    undone = _undone_ids(db, events)

    # Of the first change after the moment: what the field held until then.
    earlier: dict[tuple[UUID, str], Any] = {}
    # The playthroughs that decisions which still stand put each recording in.
    placed: set[tuple[UUID, UUID | None]] = set()

    for item in events:
        stands = item.id not in undone and not _undoes_another(item)

        for name, change in (item.changes or {}).items():
            row_type, row_id, field_name = _parse(item, name)

            if row_type != "recording" or UUID(row_id) not in rows:
                continue

            earlier.setdefault((UUID(row_id), field_name), change["before"])

            if field_name == OWN_PLACE and stands:
                before_id, after_id = _playthrough_in(change["before"]), _playthrough_in(change["after"])

                if before_id != after_id:
                    placed.add((UUID(row_id), after_id))

    def was_in(row: Recording, playthrough_id: UUID | None) -> bool:
        place = earlier.get((row.id, OWN_PLACE), read_field(row, OWN_PLACE))
        return _playthrough_in(place) == playthrough_id

    def was_joined(row: Recording) -> bool:
        return earlier.get((row.id, "merged_into_id"), row.merged_into_id) is not None

    return {
        recording.id
        for recording in recordings
        if any((row.id, recording.playthrough_id) in placed for row in versions[recording.id])
        # The place of a copy goes to its original, so it may be older than the original's own.
        and not any(
            was_in(row, recording.playthrough_id)
            for row in versions[recording.id]
            if row is recording or not was_joined(row)
        )
    }


def _joined_recordings(db: Session, recording: Recording) -> list[Recording]:
    """The recordings that became part of this one, also through each other."""
    found: list[Recording] = []
    into = [recording.id]

    while into:
        joined = db.scalars(select(Recording).where(Recording.merged_into_id.in_(into))).all()
        found += joined
        into = [item.id for item in joined]

    return found


def _given_another_game(db: Session, recordings: Sequence[Recording], moment: datetime) -> set[UUID]:
    """Of these recordings, whose game is not that of their playthrough: those for which that follows from
    what the owner decided, and not only from a folder that was renamed.
    """
    if not recordings:
        return set()

    titles = TitleBook(db)
    decisions = _game_decisions_since(db, moment)
    found: set[UUID] = set()

    for recording in recordings:
        playthrough = db.get_one(Playthrough, recording.playthrough_id)

        if (
            recording.game_origin == "owner"
            or playthrough.removed_at is not None
            or _is_explained(db, recording, playthrough, decisions, titles)
        ):
            found.add(recording.id)

    return found


def _game_decisions_since(db: Session, moment: datetime) -> list[ActivityEvent]:
    """Joining and splitting games and names, as far as it changed something since this moment. A decision
    that was made and undone since changed nothing; undoing an older one did.
    """
    events = db.scalars(
        select(ActivityEvent).where(
            ActivityEvent.occurred_at >= moment,
            ActivityEvent.outcome == "succeeded",
            or_(
                ActivityEvent.action.startswith("game.merged"),
                ActivityEvent.action.startswith("game.alias_", autoescape=True),
            ),
        )
    ).all()
    undone = _undone_ids(db, events)

    return [
        item
        for item in events
        if item.id not in undone
        and not (
            _undoes_another(item) and db.get_one(ActivityEvent, item.corrects_event_id).occurred_at >= moment
        )
    ]


def _is_explained(
    db: Session,
    recording: Recording,
    playthrough: Playthrough,
    decisions: Sequence[ActivityEvent],
    titles: TitleBook,
) -> bool:
    """Whether one of these decisions made the game of the recording differ from its playthrough's."""
    both = {recording.game_id, titles.final_id(playthrough.game_id)}
    folder_keys = _folder_keys(db, recording) if decisions else set()

    for item in decisions:
        for name, change in (item.changes or {}).items():
            row_type, row_id, field_name = _parse(item, name)

            if row_type == "game" and field_name == "merged_into_id":
                game = db.get_one(Game, UUID(row_id))
                other_ids = [UUID(value) for value in (change["before"], change["after"]) if value]

                if game.merged_into_id is None:
                    # Taken apart again: one has the recording and the other the playthrough.
                    explains = both <= {game.id, *(titles.final_id(other_id) for other_id in other_ids)}
                else:
                    explains = game.title_key in folder_keys and titles.final_id(game.id) in both
            elif row_type == "game_alias":
                # None when undo took the name away.
                alias = db.get(GameAlias, UUID(row_id))
                explains = (
                    alias is not None
                    and alias.alias_key in folder_keys
                    and titles.final_id(alias.game_id) in both
                )
            else:
                explains = False

            if explains:
                return True

    return False


def _folder_keys(db: Session, recording: Recording) -> set[str]:
    """The names of the folders that the files of this recording are in, in a comparable form."""
    paths = db.scalars(
        select(Entry.relative_path)
        .join(Rendition, Rendition.content_id == Entry.content_id)
        .where(Rendition.recording_id == recording.id, Entry.kind == "file")
    )

    return {name_key(folder) for path in paths for folder in path.split("/")[:-1]}


def _undone_ids(db: Session, events: Sequence[ActivityEvent]) -> set[UUID]:
    """Those of these events that were undone."""
    ids_by_key = {f"{UNDO_KEY_PREFIX}{event.id}": event.id for event in events}
    keys = db.scalars(
        select(ActivityEvent.idempotency_key).where(ActivityEvent.idempotency_key.in_(ids_by_key))
    )

    return {ids_by_key[key] for key in keys if key is not None}


def _undoes_another(event: ActivityEvent) -> bool:
    return (
        event.corrects_event_id is not None
        and event.idempotency_key == f"{UNDO_KEY_PREFIX}{event.corrects_event_id}"
    )


def _playthrough_in(place: Any) -> UUID | None:
    """The playthrough in an `own_place` value."""
    return UUID(place["playthrough_id"]) if place and place["playthrough_id"] else None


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


def _parse(event: ActivityEvent, name: str) -> tuple[str, str, str]:
    row, separator, field_name = name.rpartition(".")

    if not separator:
        return event.target_type, event.target_id or "", name

    row_type, _, row_id = row.partition(":")

    return row_type, row_id, field_name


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
