"""Undoing the decisions of this package, for the history.

Only the rules that a decision made can block its undo: corrections, merges, names, joined files, and a new
game that something else depends on. The place of a recording in a playthrough never does:

- A place that the decision changed goes back when no later decision touched it and it fits: the
  playthrough is in use, and has the game of the recording. One that does not fit stays where it is, and
  that counts for whether the others fit.
- Every other place stays as it is now. A playthrough that holds recordings is never taken away, and
  neither is the game it needs.
- A playthrough goes along when all its recordings have another game after the undo, for example because it
  had followed its folder. One in which the owner brought two games together keeps its own game.
- When files become one recording again, a place that the owner chose since goes to that recording. When
  both have one, that of the recording that stays wins, and the other is counted as not back.
- The history entry says how many recordings are not back in the playthrough they were in.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from runback.activity.models import ActivityEvent
from runback.activity.service import APP, OWNER
from runback.activity.undo import (
    UNDO_KEY_PREFIX,
    ChangedField,
    Restored,
    UndoStep,
    changed_field,
    newer_changes,
    plan,
)
from runback.core.db import Base, Json
from runback.core.errors import Conflict
from runback.games.changes import (
    ACTIVE,
    EARLIER_CHECK,
    EARLIER_MEMBERS,
    EARLIER_PLAYTHROUGH,
    EXISTS,
    OWN_DATE,
    OWN_PLACE,
    ROW_TYPES,
    TYPE_NAMES,
    read_field,
    row_id,
    write_field,
)
from runback.games.decisions import recording_label, resolve_recording
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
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

# A row, by type and id, and the name of one of its fields.
type Field = tuple[str, str, str]


def gives_way(event: ActivityEvent, name: str) -> bool:
    """Whether this field keeps its present value when it changed since, instead of blocking the undo."""
    row_type, _, field_name = _parse(event, name)

    if field_name == "reviewed_at":
        # A correction also marks the recording as reviewed. The correction itself is what counts then.
        return any(_parse(event, other)[0] == "game_rule" for other in event.changes or {})

    return row_type == "playthrough" or field_name == OWN_PLACE


def is_note(event: ActivityEvent, name: str) -> bool:
    """Whether this only tells where recordings were. Other decisions can say it of the same playthrough."""
    return _parse(event, name)[2] in (EARLIER_MEMBERS, EARLIER_PLAYTHROUGH)


def current_values(db: Session, event: ActivityEvent, *, lock: bool = True) -> Mapping[str, Any] | None:
    """What the changed fields hold now, or None when a row is gone. `lock`: nothing may change them
    until the transaction ends.
    """
    if lock:
        lock_library(db)

    values: dict[str, Any] = {}

    for name in event.changes or {}:
        row_type, item_id, field_name = _parse(event, name)
        row = _find(db, row_type, item_id, lock=lock)

        if field_name == EXISTS:
            values[name] = row is not None
        elif row is None:
            return None
        else:
            values[name] = read_field(row, field_name)

            # Without the game, newer decisions would lead to something that is gone.
            if (
                isinstance(row, Game)
                and field_name == ACTIVE
                and values[name]
                and _used_since(db, row, event)
            ):
                values[name] = "in use"

    return values


def restore_values(db: Session, event: ActivityEvent, steps: Sequence[UndoStep]) -> Restored:
    return _Undo(db, event, steps).run()


class _Undo:
    """One undo by the owner: of a whole decision, or of one part of it."""

    def __init__(self, db: Session, event: ActivityEvent, steps: Sequence[UndoStep]) -> None:
        self.db = db
        self.event = event
        self.steps = list(steps)
        self.decision = _whole_decision(db, event)
        self.parts = list(
            db.scalars(
                select(ActivityEvent)
                .where(
                    ActivityEvent.parent_event_id == self.decision.id, ActivityEvent.outcome == "succeeded"
                )
                .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
            )
        )
        self._add_recordings_of_new_playthroughs()

        # Per field that goes back: its value now, and the one from before the decision.
        self.values_now: dict[Field, Any] = {}
        self.values_before: dict[Field, Any] = {}

        for step in self.steps:
            self._ask_for(step)

        # What has to follow, with the value it had at the start.
        self.followed: dict[Field, Any] = {}
        # Recordings that become one of their own again.
        self.separated: set[UUID] = set()
        # Recordings that become part of another one again.
        self.joined: set[UUID] = set()
        self.kept_games: set[str] = set()
        # The playthroughs that recordings lose because this undo makes them one recording again.
        self.given_up: dict[UUID, UUID] = {}

    def run(self) -> Restored:
        # Takes in what changed on disk first, so that the rest is about this undo only.
        refresh_library(self.db)
        self.games_before = {
            item.id: (item.game_id, _games_of(self._owner_members(item)))
            for item in self.db.scalars(select(Playthrough))
        }
        self.unreachable_before = {item.id for item in self._unreachable(TitleBook(self.db))}

        self._restore_rules()
        self.other_game = set(refresh_library(self.db).recordings) | self._corrected_recordings()
        self.titles = TitleBook(self.db)
        self._add_places_of_corrected_recordings()

        self._give_places_back()

        for playthrough in self._in_use():
            self._follow_recordings(playthrough, self._owner_members(playthrough))

        self._remove_empty_playthroughs()
        self._keep_playthroughs_reachable()
        self._refresh()

        steps = self._steps_done()
        not_back = self._recordings_not_back()
        self._check_joined_files()

        return Restored(steps, self._other_changes(), not_back, self._note(not_back))

    # ------------------------------------------------------------ what belongs together

    def _add_recordings_of_new_playthroughs(self) -> None:
        """Undoing only the part that made a playthrough also takes out what the same decision put in."""
        if self.event.parent_event_id is None:
            return

        made = {
            item_id
            for step in self.steps
            for name, change in step.changes.items()
            for row_type, item_id, field_name in [_parse(step.event, name)]
            if (row_type, field_name) == ("playthrough", ACTIVE) and change["after"] is False
        }

        for part in reversed(self.parts) if made else ():
            places = [
                change["after"]
                for name, change in (part.changes or {}).items()
                if _parse(part, name)[2] == OWN_PLACE
            ]

            if any(place is not None and place["playthrough_id"] in made for place in places):
                self.steps += plan(self.db, part, OWNER, lock=True).steps

    def _add_places_of_corrected_recordings(self) -> None:
        """Undoing only the part that corrected a recording also gives it the place back that it lost."""
        if self.event.parent_event_id is None:
            return

        done = {step.event.id for step in self.steps}

        for part in reversed(self.parts):
            if part.id in done or not any(
                name == OWN_PLACE and UUID(item_id) in self.other_game
                for _, item_id, name in (_parse(part, name) for name in part.changes or {})
            ):
                continue

            for step in plan(self.db, part, OWNER, lock=True).steps:
                self.steps.append(step)
                self._ask_for(step)

    def _corrected_recordings(self) -> set[UUID]:
        """What the corrections in question are about, also when another one keeps the game as it is."""
        rules = [self._row(changed) for changed in self.values_before if changed[0] == "game_rule"]

        return {rule.recording_id for rule in rules if rule.recording_id is not None}

    def _step_that_brings_back(self, playthrough: Playthrough) -> UndoStep | None:
        """For one recording of a decision that also took its playthrough away."""
        if self.event.parent_event_id is None:
            return None

        for part in self.parts:
            for name, change in (part.changes or {}).items():
                if _parse(part, name) == _field(playthrough, ACTIVE) and change["after"] is False:
                    steps = plan(self.db, part, OWNER, lock=True).steps

                    return next((step for step in steps if name in step.changes), None)

        return None

    def _ask_for(self, step: UndoStep) -> None:
        # Newest first, so the value from before the oldest change is what remains.
        for name, change in step.changes.items():
            changed = _parse(step.event, name)
            self.values_now.setdefault(changed, change["before"])
            self.values_before[changed] = change["after"]

    # ------------------------------------------------------------ rules and other answers

    def _restore_rules(self) -> None:
        """Everything but places, and what depends on them."""
        members = [item for item in self._in_use() if _field(item, "origin") in self.values_before]
        placed_later = self._changed_later(
            _field(recording, OWN_PLACE) for item in members for recording in self._owner_members(item)
        )

        # The result of a check goes last: moving a copy to another recording clears it.
        for changed, value in sorted(
            self.values_before.items(), key=lambda item: item[0][2] == EARLIER_CHECK
        ):
            row_type, item_id, field_name = changed
            row = self._row(changed)

            if field_name == EXISTS:
                if value and row is None and row_type == "dismissed_suggestion":
                    self.db.add(DismissedSuggestion(key=item_id))
                elif not value and row is not None:
                    self.db.delete(row)

                continue

            if row is None or field_name in (OWN_PLACE, EARLIER_PLAYTHROUGH, EARLIER_MEMBERS):
                continue

            if isinstance(row, Playthrough):
                if field_name == ACTIVE and not value:
                    continue

                # As a suggestion again, its recordings lose their numbers: later ones would come first.
                if field_name == "origin" and any(
                    _field(recording, OWN_PLACE) in placed_later for recording in self._owner_members(row)
                ):
                    continue

            if isinstance(row, Recording) and field_name == "merged_into_id":
                if value is None:
                    self.separated.add(row.id)
                elif row.merged_into_id is None:
                    self.joined.add(row.id)

            write_field(row, field_name, _from_json(row, field_name, value))

        self.db.flush()
        self._refuse_to_hide_answers()
        self._refuse_versions_of_joined_recordings()

        for recording_id in sorted(self.joined):
            self._hand_later_place_over(self.db.get_one(Recording, recording_id))

    def _refuse_to_hide_answers(self) -> None:
        """Joined again, a recording no longer shows the title and date that the owner gave it since."""
        answers = [
            ("recording", str(item), name) for item in sorted(self.joined) for name in ("title", OWN_DATE)
        ]

        for _, recording_id, _ in sorted(self._changed_later(answers)):
            recording = self.db.get_one(Recording, UUID(recording_id))
            raise Conflict(
                f"The title or date of “{recording_label(self.db, recording)}” changed afterwards, and this"
                " would hide it. Undo that change first.",
                code="undo_changed_since",
            )

    def _refuse_versions_of_joined_recordings(self) -> None:
        """Every version belongs to a recording that is shown. The refresh relies on it, so this comes
        first. A copy that was joined with another file since the decision would break it.
        """
        recording = self.db.scalars(
            select(Recording)
            .join(Rendition, Rendition.recording_id == Recording.id)
            .where(Recording.merged_into_id.is_not(None))
            .order_by(Recording.id)
            .limit(1)
        ).one_or_none()

        if recording is not None:
            raise Conflict(
                f"“{recording_label(self.db, recording)}” became one recording with another file since."
                " Separate those first.",
                code="undo_changed_since",
            )

    def _hand_later_place_over(self, recording: Recording) -> None:
        """What the owner placed since it was separated stays there, as the recording it is part of again."""
        place = read_field(recording, OWN_PLACE)
        mine = _field(recording, OWN_PLACE)

        if not place or place["playthrough_id"] is None or not self._changed_later([mine]):
            return

        shown = resolve_recording(self.db, recording.id)
        theirs = _field(shown, OWN_PLACE)
        their_place = read_field(shown, OWN_PLACE)

        if not their_place or their_place["playthrough_id"] != place["playthrough_id"]:
            is_theirs_later = bool(self._changed_later([theirs]))

            # ASSUMPTION(contract 23): one recording cannot be in two playthroughs. When the owner chose both
            # since, the recording that stays keeps its own, and the copy has its place again once separated.
            if is_theirs_later and their_place and their_place["playthrough_id"] is not None:
                self.given_up[recording.id] = UUID(place["playthrough_id"])
                return

            # What the decision itself changed is compared with the place from before it.
            if shown.playthrough_id is not None and theirs not in self.values_before:
                self.given_up[shown.id] = shown.playthrough_id

            self._follow(shown, OWN_PLACE, place)
            self._remember_as_moved(recording, their_place, place)

        # The place from before would take it out again.
        self.values_before.pop(theirs, None)

    def _remember_as_moved(self, recording: Recording, before: Json | None, after: Json) -> None:
        """So that separating the two again takes the place back, as after accepting a copy."""
        pair = self.db.scalars(
            select(CopyCandidate)
            .where(
                CopyCandidate.state == "accepted",
                CopyCandidate.merged["copy_recording_id"].astext == str(recording.id),
            )
            .order_by(CopyCandidate.decided_at.desc())
            .limit(1)
        ).one_or_none()

        if pair is not None and pair.merged is not None:
            fields = {**pair.merged["fields"], OWN_PLACE: {"before": before, "after": after}}
            pair.merged = {**pair.merged, "fields": fields}

    # ------------------------------------------------------------ places

    def _give_places_back(self) -> None:
        """Decides for all playthroughs together: a recording that cannot go back stays where it is, and then
        others may not fit there. So it is tried again without that one, until all the others fit.
        """
        places = self._places_to_give_back()
        staying: set[UUID] = set()

        while True:
            steps, followed = list(self.steps), dict(self.followed)
            values_now, values_before = dict(self.values_now), dict(self.values_before)
            attempt = self.db.begin_nested()
            misfits = self._try_places(places, staying)

            if not misfits:
                attempt.commit()
                return

            attempt.rollback()
            self.steps, self.followed = steps, followed
            self.values_now, self.values_before = values_now, values_before
            self.titles = TitleBook(self.db)
            staying |= misfits

    def _places_to_give_back(self) -> dict[UUID, Json | None]:
        places = {
            UUID(item_id): value
            for (_, item_id, name), value in self.values_before.items()
            if name == OWN_PLACE
        }

        # A separated recording still has the place from before it was joined.
        for recording_id in self.separated - places.keys():
            places[recording_id] = read_field(self.db.get_one(Recording, recording_id), OWN_PLACE)

        joined_since = self._joined_since(places)

        return {item: place for item, place in sorted(places.items()) if item not in joined_since}

    def _try_places(self, places: Mapping[UUID, Json | None], staying: Collection[UUID]) -> set[UUID]:
        """Gives all places back but those of `staying`. Returns the recordings that turn out not to fit."""
        returning: dict[UUID, list[tuple[Recording, Json]]] = defaultdict(list)

        for recording_id, place in places.items():
            recording = self.db.get_one(Recording, recording_id)

            if recording_id in staying:
                if recording_id in self.separated:
                    self._follow(recording, OWN_PLACE, None)
            elif recording.merged_into_id is None and place and place["playthrough_id"]:
                returning[UUID(place["playthrough_id"])].append((recording, place))
            else:
                write_field(recording, OWN_PLACE, place)

        self.db.flush()
        # Without those that only get another number in the same playthrough.
        on_their_way = {
            recording.id
            for playthrough_id, group in returning.items()
            for recording, _ in group
            if recording.playthrough_id != playthrough_id or recording.id in self.separated
        }
        misfits: set[UUID] = set()

        for playthrough_id, group in sorted(returning.items()):
            playthrough = self.db.get_one(Playthrough, playthrough_id)
            arriving = [recording for recording, _ in group if recording.id in on_their_way]
            # Some of the group can be in it already, because their folder suggests it.
            present = {*self._owner_members(playthrough), *(recording for recording, _ in group)}
            others = [item for item in sorted(present, key=_id_of) if item.id not in on_their_way]
            misfits |= {item.id for item in arriving} - self._fitting(playthrough, others, arriving)

        if misfits:
            return misfits

        for group in returning.values():
            for recording, place in group:
                write_field(recording, OWN_PLACE, place)

        self.db.flush()

        return self._not_suggested(
            item for item, place in places.items() if place is None and item not in staying
        )

    def _fitting(
        self, playthrough: Playthrough, staying: Sequence[Recording], returning: Sequence[Recording]
    ) -> set[UUID]:
        """Which of these recordings can be in this playthrough again, next to those that stay in it."""
        step = None if playthrough.removed_at is None else self._step_that_brings_back(playthrough)

        if playthrough.removed_at is not None and step is None:
            return set()

        self._follow_recordings(playthrough, staying)
        games = _games_of(staying)
        their_games = _games_of(returning)

        # Without others in it, the playthrough can go along: a suggested one always follows its folder, and
        # no owner chose another game for recordings whose folder was renamed.
        if not games and len(their_games) == 1 and playthrough.game_id not in their_games:
            chosen = any(item.game_origin == "owner" for item in returning if item.game_id is not None)

            if playthrough.origin == "suggested" or not chosen:
                self._follow(playthrough, "game_id", str(next(iter(their_games))))

        if self.titles.final(playthrough.game_id) is not None:
            games = games | {playthrough.game_id}

        fitting = {item.id for item in returning if item.game_id in games or (item.game_id is None and games)}

        if step is not None and fitting:
            self.steps.append(step)
            self._ask_for(step)
            write_field(playthrough, ACTIVE, True)

        return fitting

    def _not_suggested(self, recording_ids: Iterable[UUID]) -> set[UUID]:
        """Where a suggestion applied before, but its playthrough does not take the recording back now."""
        expected = self._earlier_playthroughs()
        waiting = [
            recording
            for recording_id in recording_ids
            if expected.get(recording_id) is not None
            and (recording := self.db.get_one(Recording, recording_id)).merged_into_id is None
        ]

        if not waiting:
            return set()

        self._refresh()

        return {item.id for item in waiting if item.playthrough_id != expected[item.id]}

    def _follow_recordings(self, playthrough: Playthrough, members: Sequence[Recording]) -> None:
        """Gives a playthrough the game of its recordings when this undo made them differ."""
        games = _games_of(members)
        is_reachable = self.titles.final(playthrough.game_id) is not None

        if not games or (playthrough.game_id in games and is_reachable):
            return

        # They differed already, because a folder was renamed: that is for the owner to decide.
        if is_reachable and self.games_before.get(playthrough.id) == (playthrough.game_id, games):
            return

        numbers = Counter(item.game_id for item in members if item.game_id is not None)
        self._follow(playthrough, "game_id", str(numbers.most_common(1)[0][0]))

    # ------------------------------------------------------------ playthroughs and their games

    def _remove_empty_playthroughs(self) -> None:
        """Those that the decision made, unless they hold what the owner put there."""
        for changed, value in self.values_before.items():
            playthrough = self._row(changed)

            if not isinstance(playthrough, Playthrough) or changed[2] != ACTIVE or value:
                continue

            links = select(CompanionLink.id).where(
                CompanionLink.playthrough_id == playthrough.id, CompanionLink.state == "accepted"
            )

            if not self._owner_members(playthrough) and self.db.scalar(links.limit(1)) is None:
                write_field(playthrough, ACTIVE, False)

        self.db.flush()

    def _keep_playthroughs_reachable(self) -> None:
        """A playthrough in a removed game is on no page. These could not go along with a recording."""
        self.titles = TitleBook(self.db)

        for playthrough in self._unreachable(self.titles):
            if playthrough.id in self.unreachable_before:
                continue

            earlier_game = self.titles.final(self.games_before[playthrough.id][0])
            brought_back = self.values_before.get(_field(playthrough, ACTIVE)) is True

            if earlier_game is not None:
                self._follow(playthrough, "game_id", str(earlier_game.id))
            elif brought_back and not self._owner_members(playthrough):
                write_field(playthrough, ACTIVE, False)
            else:
                self._keep_game(playthrough)

    def _keep_game(self, playthrough: Playthrough) -> None:
        game = self.db.get_one(Game, playthrough.game_id)

        while game.merged_into_id is not None:
            game = self.db.get_one(Game, game.merged_into_id)

        # The folders may have given a game of the same name by now.
        same_name = self.titles.find(game.title)

        if same_name is not None:
            self._follow(playthrough, "game_id", str(same_name.id))
            return

        self._follow(game, ACTIVE, True)
        self.db.flush()
        self.titles = TitleBook(self.db)
        self.kept_games.add(game.title)

    def _unreachable(self, titles: TitleBook) -> list[Playthrough]:
        """Playthroughs in use that hold the owner's grouping while their game was removed."""
        query = (
            select(Playthrough)
            .where(
                Playthrough.removed_at.is_(None),
                or_(
                    Playthrough.origin == "owner",
                    select(Recording.id).where(_placed_by_owner_in(Playthrough.id)).exists(),
                ),
            )
            .order_by(Playthrough.id)
        )

        return [item for item in self.db.scalars(query) if titles.final(item.game_id) is None]

    # ------------------------------------------------------------ the result

    def _steps_done(self) -> list[UndoStep]:
        """The steps with only what was really put back."""
        put_back = {
            changed for changed, value in self.values_now.items() if self._present_value(changed) != value
        }
        done: list[UndoStep] = []

        for step in self.steps:
            changes: Json = {}
            note = ""

            for name, change in step.changes.items():
                changed = _parse(step.event, name)

                if changed[2] == EARLIER_MEMBERS:
                    left = change["after"]
                    back = [item for item in left if self._is_in(UUID(item), UUID(changed[1]))]

                    if back:
                        changes[name] = {**change, "after": back}

                    if back and len(back) < len(left):
                        note = f" {len(back)} of {len(left)} came back."
                elif changed in put_back:
                    changes[name] = change

            done.append(UndoStep(step.event, changes, note))

        return done

    def _is_in(self, recording_id: UUID, playthrough_id: UUID) -> bool:
        """Also when the recording is shown as part of another one."""
        return resolve_recording(self.db, recording_id).playthrough_id == playthrough_id

    def _other_changes(self) -> Json:
        changes: Json = {}

        for changed, before in self.followed.items():
            row_type, item_id, field_name = changed
            after = self._present_value(changed)

            if changed not in self.values_before and after != before:
                changes[f"{row_type}:{item_id}.{field_name}"] = {"before": before, "after": after}

        return changes

    def _earlier_playthroughs(self) -> dict[UUID, UUID | None]:
        """The playthrough that held each recording before the decision, as far as that changed.

        For one part of a decision: only the recordings that it is about.
        """
        is_whole = self.event.id == self.decision.id
        done = {step.event.id for step in self.steps}
        found: dict[UUID, UUID | None] = {}

        for event in (self.decision, *self.parts):
            is_included = is_whole or event.id in done
            changes = {
                _parse(event, name): change["before"] for name, change in (event.changes or {}).items()
            }

            for (_, item_id, name), before in changes.items():
                if name == EARLIER_MEMBERS:
                    for member in map(UUID, before):
                        if is_included or member in self.other_game:
                            found.setdefault(member, UUID(item_id))
                elif name in (OWN_PLACE, EARLIER_PLAYTHROUGH) and (
                    is_included or UUID(item_id) in self.other_game
                ):
                    place = changes.get(("recording", item_id, OWN_PLACE))
                    earlier = (
                        place["playthrough_id"]
                        if place
                        else changes.get(("recording", item_id, EARLIER_PLAYTHROUGH))
                    )
                    found.setdefault(UUID(item_id), UUID(earlier) if earlier else None)

        return found

    def _recordings_not_back(self) -> int:
        earlier = {item: found for item, found in self._earlier_playthroughs().items() if found is not None}
        joined_since = self._joined_since(earlier)
        # Those that the decision found as part of another recording have no place of their own.
        expected = {
            item: found
            for item, found in earlier.items()
            if item in joined_since or self.db.get_one(Recording, item).merged_into_id is None
        }

        return sum(not self._is_in(item, found) for item, found in (expected | self.given_up).items())

    def _note(self, not_back: int) -> str:
        sentences = [
            f"“{title}” stays, because it still has a playthrough." for title in sorted(self.kept_games)
        ]

        if not_back:
            what = "1 recording is" if not_back == 1 else f"{not_back} recordings are"
            sentences.append(f"{what} not back in the earlier playthrough.")

        return "".join(f" {sentence}" for sentence in sentences)

    def _check_joined_files(self) -> None:
        moved = [
            UUID(item_id)
            for row_type, item_id, name in self.values_before
            if (row_type, name) == ("rendition", "recording_id")
        ]
        unchecked = select(Rendition.content_id).where(
            Rendition.id.in_(moved),
            Rendition.home_recording_id.is_not(None),
            Rendition.evidence.is_(None),
        )

        # Last: queuing holds a lock on the job until the transaction ends.
        for content_id in self.db.scalars(unchecked.order_by(Rendition.content_id)).all():
            check_alignment(self.db, content_id, actor=APP)

    # ------------------------------------------------------------ helpers

    def _refresh(self) -> None:
        refresh_library(self.db)
        self.titles = TitleBook(self.db)

    def _in_use(self) -> list[Playthrough]:
        query = select(Playthrough).where(Playthrough.removed_at.is_(None)).order_by(Playthrough.id)

        return list(self.db.scalars(query))

    def _owner_members(self, playthrough: Playthrough) -> list[Recording]:
        query = select(Recording).where(_placed_by_owner_in(playthrough.id))

        return list(self.db.scalars(query.order_by(Recording.position, Recording.id)))

    def _joined_since(self, recording_ids: Collection[UUID]) -> set[UUID]:
        """Those that are part of another recording now, and were not when the decision was made."""
        joined = {
            item
            for item in recording_ids
            if item not in self.joined and self.db.get_one(Recording, item).merged_into_id is not None
        }

        # Only separating a copy also changes recordings that were part of another one already.
        if self.decision.action != "copy.separated":
            return joined

        changed = self._changed_later(("recording", str(item), "merged_into_id") for item in joined)

        return {UUID(item_id) for _, item_id, _ in changed}

    def _changed_later(self, fields: Iterable[Field]) -> set[Field]:
        """Those of these fields that a decision after this one changed, as far as it still stands."""
        moment = (self.decision.occurred_at, self.decision.id)
        changed_at: dict[ChangedField, tuple[datetime, UUID]] = dict.fromkeys(fields, moment)
        found = newer_changes(
            self.db, changed_at, except_for={self.decision.id, *(item.id for item in self.parts)}
        )

        return {(row_type, item_id or "", name) for row_type, item_id, name in found}

    def _follow(self, row: Base, name: str, value: Any) -> None:
        """Changes a field that no step is about, or in another way than the step."""
        self.followed.setdefault(_field(row, name), to_jsonable_python(read_field(row, name)))
        write_field(row, name, _from_json(row, name, value))

    def _row(self, changed: Field) -> Any:
        row_type, item_id, _ = changed
        model = ROW_TYPES[row_type]

        return self.db.get(model, item_id if model is DismissedSuggestion else UUID(item_id))

    def _present_value(self, changed: Field) -> Any:
        row = self._row(changed)

        if changed[2] == EXISTS:
            return row is not None

        return None if row is None else to_jsonable_python(read_field(row, changed[2]))


# ---------------------------------------------------------------- rows


def _field(row: Base, name: str) -> Field:
    return TYPE_NAMES[type(row)], row_id(row), name


def _id_of(recording: Recording) -> UUID:
    return recording.id


def _games_of(recordings: Iterable[Recording]) -> frozenset[UUID]:
    return frozenset(item.game_id for item in recordings if item.game_id is not None)


def _placed_by_owner_in(playthrough_id: Any) -> ColumnElement[bool]:
    return and_(
        Recording.playthrough_id == playthrough_id,
        Recording.playthrough_origin == "owner",
        Recording.merged_into_id.is_(None),
    )


def _used_since(db: Session, game: Game, event: ActivityEvent) -> bool:
    """Whether a rule or link that this decision did not make refers to the game."""
    uses: list[tuple[Any, ColumnElement[bool]]] = [
        (GameRule, and_(GameRule.game_id == game.id, GameRule.revoked_at.is_(None))),
        (Game, Game.merged_into_id == game.id),
        (
            GameAlias,
            and_(GameAlias.game_id == game.id, GameAlias.origin == "owner", GameAlias.state == "accepted"),
        ),
        (CompanionLink, and_(CompanionLink.game_id == game.id, CompanionLink.state == "accepted")),
    ]
    own_rows = _rows_of_decision(db, event)

    return any(
        (TYPE_NAMES[model], str(item_id)) not in own_rows
        for model, condition in uses
        for item_id in db.scalars(select(model.id).where(condition))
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
