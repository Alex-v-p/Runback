"""Undoing the decisions of this package, for the history.

The history compares the present values of an event's fields with the recorded ones and refuses when they
differ. What follows from the restored values is worked out once, just before the commit.

The rule for the owner's grouping: an undo only gives a place back that the undone decision itself changed,
and that no later decision touched. Every other place stays as it is now, also when its recording has
another game than its playthrough after the undo. When a place cannot be given back, a later one would get
lost, or a playthrough would end up in a removed game, the whole undo is refused and nothing changes. A place
that a folder suggests counts as well: history never says that a recording went back when it did not.
`_refuse_to_lose_places` is the only place that decides about this, and nothing in this module takes a
recording out of a playthrough by itself.
"""

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import ColumnElement, and_, func, or_, select, tuple_
from sqlalchemy import event as orm_events
from sqlalchemy.orm import Session, aliased

from runback.activity.models import ActivityEvent
from runback.activity.service import APP
from runback.activity.undo import UNDO_KEY_PREFIX, changed_field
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
from runback.games.decisions import CorrectionTarget, covered_files, recording_label, resolve_recording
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
from runback.games.titles import is_run_name
from runback.sources.models import Entry, EntryContent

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

# What decides whether a place can be given back.
FOLLOWED_FIELDS = GAME_FIELDS | {("recording", OWN_PLACE), ("playthrough", ACTIVE)}


@dataclass(frozen=True)
class Difference:
    """A field that differs from just before the undone decision."""

    # The value it had then.
    before: Any
    # The event that gave it the present value. An undo that brought an older value back since the decision
    # does not count: then it is the event that first gave that value.
    changed_by: ActivityEvent


@dataclass
class Restored:
    """What was undone in this transaction, as far as something else follows from it."""

    # The oldest undone decision: for a part, the whole decision.
    oldest: ActivityEvent
    # Playthroughs that no game page showed before the undo either.
    unreachable_before: set[UUID]
    # Contents that went to another recording.
    contents: set[UUID] = field(default_factory=set)
    # Recordings whose place was put back, with the playthrough they were in before the undo.
    placed: dict[UUID, UUID | None] = field(default_factory=dict)
    # Recordings that became one of their own again, and those that became part of another one again.
    separated: set[UUID] = field(default_factory=set)
    joined: set[UUID] = field(default_factory=set)
    # Playthroughs that are in use or out of use again, or that went back to another game.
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

            # A suggestion follows its folder without a decision, also while it is out of use. The refresh
            # gives it the right game again once it is back in use.
            if (
                isinstance(row, Playthrough)
                and field_name == "game_id"
                and row.origin == "suggested"
                and row.removed_at is not None
            ):
                values[name] = (event.changes or {})[name]["after"]

            # Without the row, newer decisions would lead to something that is gone.
            if field_name == ACTIVE and values[name] and _used_elsewhere(db, row, event):
                values[name] = "in use"

            # As a suggestion again, its other recordings lose their numbers: newer ones would come first.
            if (
                isinstance(row, Playthrough)
                and field_name == "origin"
                and values[name] == "owner"
                and _has_later_placements(db, row, event)
            ):
                values[name] = "in use"

    return values


def restore_values(db: Session, event: ActivityEvent, values: Mapping[str, Any]) -> None:
    """Puts the values back."""
    whole = _whole_decision(db, event)
    restored: Restored | None = db.info.get(RESTORED)

    if restored is None:
        restored = db.info[RESTORED] = Restored(whole, _unreachable_playthroughs(db))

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
            elif isinstance(row, Playthrough) and field_name in (ACTIVE, "game_id"):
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

    _refuse_versions_of_joined_recordings(db)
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


def _refuse_versions_of_joined_recordings(db: Session) -> None:
    """Every version belongs to a recording that is shown. The refresh relies on it, so this comes first.

    A copy that was joined with another file since the decision would break it.
    """
    recording = db.scalars(
        select(Recording)
        .join(Rendition, Rendition.recording_id == Recording.id)
        .where(Recording.merged_into_id.is_not(None))
        .order_by(Recording.id)
        .limit(1)
    ).one_or_none()

    if recording is not None:
        raise Conflict(
            f"“{recording_label(db, recording)}” became one recording with another file since. Separate those"
            " first.",
            code="undo_changed_since",
        )


def _refuse_to_lose_places(db: Session, restored: Restored) -> None:
    """Enforces the rule at the top of this module, on the library as it is after the undo."""
    differences = _changed_since(db, restored.oldest)
    titles = TitleBook(db)

    # Also those that this undo did not restore: the game may go while the playthrough stays behind.
    left_behind = _unreachable_playthroughs(db) - restored.unreachable_before

    for playthrough_id in sorted(restored.playthroughs | left_behind):
        playthrough = db.get_one(Playthrough, playthrough_id)

        if playthrough.removed_at is not None:
            _refuse_when_in_use(db, playthrough, differences, restored.oldest)
        elif titles.final(playthrough.game_id) is None:
            game = db.get_one(Game, playthrough.game_id)
            raise Conflict(
                f"“{playthrough.title}” would end up in the game “{game.title}”, which would not be in the"
                " library. Everything stays as it is now.",
                code="undo_game_removed",
            )

    # As a part of another recording, it is no longer shown in its own place.
    for recording_id in sorted(restored.joined):
        recording = db.get_one(Recording, recording_id)
        difference = differences.get(("recording", str(recording_id), OWN_PLACE))

        if difference is not None:
            advice = _advice([difference], restored.oldest, "You can still group the recordings by hand.")
            raise Conflict(
                f"The playthrough of “{recording_label(db, recording)}” changed afterwards, and this would"
                f" undo that as well. {advice}",
                code="undo_changed_since",
            )

    # The owner sees the recording that it became part of, and that one would stay where it is.
    for recording_id in sorted(restored.placed.keys() - restored.joined):
        recording = db.get_one(Recording, recording_id)

        if recording.merged_into_id is not None:
            raise Conflict(
                f"“{recording_label(db, recording)}” became part of another recording since, so it cannot go"
                " back to its earlier place. Separate that copy first.",
                code="undo_place_does_not_fit",
            )

    for recording, playthrough in _returned_recordings(db, restored):
        if playthrough.removed_at is not None:
            taken_apart = differences.get(("playthrough", str(playthrough.id), ACTIVE))
            causes = [] if taken_apart is None else [taken_apart]

            # Before the decision its folder did not suggest this playthrough either.
            if not causes and recording.playthrough_id is None:
                continue

            reason = "that playthrough was taken apart"
            by_hand = "You can put it in another playthrough by hand."
        else:
            causes = _causes_of_other_game(db, recording, playthrough, differences, titles)
            reason = "it has another game now"
            by_hand = "Give it the game of that playthrough again first."

            # Only a renamed folder can make them differ without a decision: no reason to refuse.
            if not causes:
                continue

        raise Conflict(
            f"“{recording_label(db, recording)}” cannot go back to “{playthrough.title}”: {reason}."
            f" {_advice(causes, restored.oldest, by_hand)}",
            code="undo_place_does_not_fit",
        )


def _refuse_when_in_use(
    db: Session, playthrough: Playthrough, differences: Mapping[Field, Difference], decision: ActivityEvent
) -> None:
    """A playthrough does not go while it holds recordings."""
    members = db.scalars(select(Recording.id).where(_placed_by_owner_in(playthrough))).all()

    if not members:
        return

    places = [differences.get(("recording", str(item), OWN_PLACE)) for item in members]
    placed_by_decision = all(item is not None and _belongs_to(item.changed_by, decision) for item in places)
    other_way = ", or undo the whole decision" if placed_by_decision else ""

    raise Conflict(
        f"“{playthrough.title}” still holds recordings. Take those out first{other_way}.",
        code="undo_playthrough_in_use",
    )


def _unreachable_playthroughs(db: Session) -> set[UUID]:
    """Playthroughs in use that hold the owner's grouping while their game was removed: no page shows them."""
    titles = TitleBook(db)
    in_use = db.scalars(
        select(Playthrough).where(
            Playthrough.removed_at.is_(None),
            or_(Playthrough.origin == "owner", _holds_owner_placements()),
        )
    )

    return {playthrough.id for playthrough in in_use if titles.final(playthrough.game_id) is None}


def _returned_recordings(db: Session, restored: Restored) -> list[tuple[Recording, Playthrough]]:
    """The recordings that this undo gives an earlier place, with the playthrough they belong in then.

    When a suggestion applies again and gives no playthrough, it is the one that the folder stands for.
    """
    found: list[tuple[Recording, Playthrough]] = []

    for recording_id in sorted(restored.placed.keys() | restored.separated):
        recording = db.get_one(Recording, recording_id)

        if recording.merged_into_id is not None:
            continue

        playthrough: Playthrough | None = None

        if recording.playthrough_id is None:
            # The owner may also have said that it belongs in none.
            if recording.playthrough_origin != "owner":
                playthrough = _folder_playthrough(db, recording)
        elif recording.playthrough_origin == "owner" and (
            recording.id in restored.separated
            # Another number within the same playthrough always fits.
            or recording.playthrough_id != restored.placed[recording.id]
        ):
            playthrough = db.get_one(Playthrough, recording.playthrough_id)

        if playthrough is not None:
            found.append((recording, playthrough))

    return found


def _folder_playthrough(db: Session, recording: Recording) -> Playthrough | None:
    """The playthrough that stands for the nearest run folder of this recording, also when out of use."""
    contents = select(Rendition.content_id).where(Rendition.recording_id == recording.id)
    files = db.scalars(
        select(Entry)
        .where(Entry.kind == "file", Entry.presence == "present", Entry.content_id.in_(contents))
        .order_by(Entry.source_id, Entry.relative_path, Entry.id)
    ).all()

    for entry in files:
        folder = db.get(Entry, entry.parent_id) if entry.parent_id else None

        while folder is not None:
            if is_run_name(folder.name):
                playthrough = db.scalars(
                    select(Playthrough).where(Playthrough.folder_entry_id == folder.id).limit(1)
                ).one_or_none()

                if playthrough is not None:
                    return playthrough

            folder = db.get(Entry, folder.parent_id) if folder.parent_id else None

    return None


def _advice(causes: Iterable[Difference], decision: ActivityEvent, by_hand: str) -> str:
    """What the owner can do about a refusal. An undo cannot be undone, so then it is `by_hand`."""
    events = [cause.changed_by for cause in causes]

    if not events or any(event.corrects_event_id is not None for event in events):
        return by_hand

    if all(_belongs_to(event, decision) for event in events):
        return "Undo the whole decision instead of this part."

    return "Undo that change first."


def _belongs_to(event: ActivityEvent, decision: ActivityEvent) -> bool:
    return decision.id in (event.id, event.parent_event_id)


def _changed_since(db: Session, decision: ActivityEvent) -> dict[Field, Difference]:
    """The followed fields that differ from just before this decision. What was changed and put back does
    not differ, however that came about.
    """
    values_before: dict[Field, Any] = {}
    # What gave each field its value, or None while it has the value from before the decision.
    causes: dict[Field, ActivityEvent | None] = {}
    # The same, from just before each event: an undo of that event brings it back.
    earlier_causes: dict[tuple[UUID, Field], ActivityEvent | None] = {}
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
        is_undo = event.idempotency_key == f"{UNDO_KEY_PREFIX}{event.corrects_event_id}"

        for name, change in (event.changes or {}).items():
            changed = _parse(event, name)
            row_type, _, field_name = changed

            if (row_type, field_name) not in FOLLOWED_FIELDS:
                continue

            values_before.setdefault(changed, change["before"])

            if is_undo and event.corrects_event_id and (event.corrects_event_id, changed) in earlier_causes:
                causes[changed] = earlier_causes[event.corrects_event_id, changed]
            else:
                earlier_causes[event.id, changed] = causes.get(changed)
                causes[changed] = event

    return {
        changed: Difference(values_before[changed], cause)
        for changed, cause in causes.items()
        if cause is not None and _present_value(db, changed) != values_before[changed]
    }


def _present_value(db: Session, changed: Field) -> Any:
    row_type, row_id, field_name = changed
    row = db.get(ROW_TYPES[row_type], UUID(row_id))

    if field_name == EXISTS:
        return row is not None

    return None if row is None else to_jsonable_python(read_field(row, field_name))


def _causes_of_other_game(
    db: Session,
    recording: Recording,
    playthrough: Playthrough,
    differences: Mapping[Field, Difference],
    titles: TitleBook,
) -> list[Difference]:
    """The differences that gave the recording another game than its playthrough. None when they agree.

    A decision that ended had linked two games, and several can form a chain: one folder was corrected to
    a game that was merged into the next one. Every link between the two games is then a cause.
    """
    if recording.game_id is None or recording.game_id == playthrough.game_id:
        return []

    def final_id(game_id: UUID) -> UUID:
        # A removed game can still be a step in between.
        return titles.final_id(game_id) or game_id

    recording_game_id = final_id(recording.game_id)
    playthrough_game_id = final_id(playthrough.game_id)
    contents = select(Rendition.content_id).where(Rendition.recording_id == recording.id)
    held = select(EntryContent.entry_id).where(EntryContent.content_id.in_(contents))
    # Also files that are gone or hold other bytes now: the recording keeps the game they gave it.
    files = {
        entry.id: entry
        for entry in db.scalars(
            select(Entry).where(Entry.kind == "file", or_(Entry.content_id.in_(contents), Entry.id.in_(held)))
        )
    }
    folder_keys = {name_key(name) for entry in files.values() for name in entry.relative_path.split("/")[:-1]}

    causes: list[Difference] = []
    links: list[tuple[UUID, UUID, Difference]] = []

    for (row_type, row_id, field_name), difference in differences.items():
        # The game that this difference leads to now, or led to before it ended.
        linked_game_id: UUID | None = None
        is_cause = False

        if row_type == "game" and field_name == "merged_into_id":
            game = db.get_one(Game, UUID(row_id))

            if difference.before is not None:
                links.append((final_id(game.id), final_id(UUID(difference.before)), difference))

            if game.merged_into_id is not None and game.title_key in folder_keys:
                linked_game_id = final_id(game.id)
        elif row_type == "game_alias":
            alias = db.get(GameAlias, UUID(row_id))

            if alias is None:
                # Without the row its name is not known any more, so any name that was taken away counts.
                is_cause = True
            elif alias.alias_key in folder_keys:
                linked_game_id = final_id(alias.game_id)
        elif row_type == "game_rule":
            rule = db.get_one(GameRule, UUID(row_id))

            if rule.game_id is not None and _is_about(db, rule, recording, files.keys()):
                rule_game_id = final_id(rule.game_id)

                # One in use gave the recording its present game, and one that ended gave it another one.
                if (rule.revoked_at is None) == (rule_game_id == recording_game_id):
                    linked_game_id = rule_game_id
        elif row_type == "rendition":
            version = db.get_one(Rendition, UUID(row_id))
            is_cause = str(recording.id) in (difference.before, str(version.recording_id))

        if linked_game_id == recording_game_id:
            is_cause = True
        elif linked_game_id is not None:
            links.append((recording_game_id, linked_game_id, difference))

        if is_cause:
            causes.append(difference)

    return causes + _links_between(recording_game_id, playthrough_game_id, links)


def _links_between(
    start: UUID, end: UUID, links: Sequence[tuple[UUID, UUID, Difference]]
) -> list[Difference]:
    """The links on the shortest way from one game to the other. None when they are not connected."""
    ways: dict[UUID, list[Difference]] = {start: []}
    waiting = deque([start])

    while waiting:
        game_id = waiting.popleft()

        if game_id == end:
            return ways[game_id]

        for one, other, difference in links:
            if game_id not in (one, other):
                continue

            next_id = other if game_id == one else one

            if next_id not in ways:
                ways[next_id] = [*ways[game_id], difference]
                waiting.append(next_id)

    return []


def _is_about(db: Session, rule: GameRule, recording: Recording, file_ids: Iterable[UUID]) -> bool:
    """Whether a correction covers this recording, also when its files are not present."""
    if rule.recording_id is not None:
        return resolve_recording(db, rule.recording_id) is recording

    return not covered_files(db, _target_of(rule), only_present=False).isdisjoint(file_ids)


def _target_of(rule: GameRule) -> CorrectionTarget:
    return CorrectionTarget(
        rule.scope,
        ids=() if rule.entry_id is None else (rule.entry_id,),
        pattern=rule.pattern,
        source_id=rule.source_id if rule.scope == "pattern" else None,
    )


# ---------------------------------------------------------------- rows in use


def _has_later_placements(db: Session, playthrough: Playthrough, event: ActivityEvent) -> bool:
    """Whether a recording got its present place in this playthrough from a decision after this one."""
    members = db.scalars(select(Recording.id).where(_placed_by_owner_in(playthrough))).all()

    if not members:
        return False

    decision = _whole_decision(db, event)
    differences = _changed_since(db, decision)
    places = [differences.get(("recording", str(item), OWN_PLACE)) for item in members]

    return any(place is not None and not _belongs_to(place.changed_by, decision) for place in places)


def _holds_owner_placements() -> ColumnElement[bool]:
    return (
        select(Recording.id)
        .where(
            Recording.playthrough_id == Playthrough.id,
            Recording.playthrough_origin == "owner",
            Recording.merged_into_id.is_(None),
        )
        .exists()
    )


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
        # As a suggestion again, a playthrough can still hold what the owner put in it.
        suggested = select(Playthrough).where(
            Playthrough.game_id == row.id,
            Playthrough.origin == "suggested",
            Playthrough.removed_at.is_(None),
        )

        if any(_has_later_placements(db, item, event) for item in db.scalars(suggested)):
            return True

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
    """The rows that the decision changed, without the parts that were undone: what refers to something
    through those rows now, came later.
    """
    whole_id = event.parent_event_id or event.id
    undoing = aliased(ActivityEvent)
    was_undone = (
        select(undoing.id)
        .where(undoing.idempotency_key == func.concat(UNDO_KEY_PREFIX, ActivityEvent.id))
        .exists()
    )
    items = db.scalars(
        select(ActivityEvent).where(
            or_(ActivityEvent.id == whole_id, ActivityEvent.parent_event_id == whole_id), ~was_undone
        )
    )

    return {_parse(item, name)[:2] for item in items for name in item.changes or {}}


def _whole_decision(db: Session, event: ActivityEvent) -> ActivityEvent:
    return db.get_one(ActivityEvent, event.parent_event_id) if event.parent_event_id else event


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
