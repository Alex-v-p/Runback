"""The owner's grouping survives undo, whatever was decided in between, and never stands in its way.

Random decisions with a fixed seed. What an undo may change is worked out from what the library looked like
around each decision, not from the history that the app uses itself.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.core.errors import Conflict, InvalidRequest
from runback.games.changes import OWN_PLACE, read_field
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    ReviewItem,
    correct_game,
    merge_games,
    remove_correction,
    review_recordings,
)
from runback.games.models import CopyCandidate, Game, GameRule, Playthrough, Recording, Rendition
from runback.games.pairs import AcceptedPair, accept_pairs, separate
from runback.games.playthroughs import (
    PlaythroughPlan,
    add_to_playthrough,
    organisation_revision,
    playthroughs_of,
    save_organisation,
)
from runback.games.reading import playthrough_order
from runback.sources.models import Entry
from tests.games.library import CannotUndo, Library, not_back

GAMES = ("Moon Ink", "Paper Summit", "Orchid Circuit")
DECISIONS_PER_SEQUENCE = 22
# These only change places and playthroughs, so their undo is never refused.
ONLY_PLACES = {"make_playthrough", "split", "reorder", "take_out", "take_apart", "add"}
# None of these is about a place. See `REASONS` in activity/undo.py, and games/undo.py.
REFUSED_FOR_A_RULE = {"undo_already_undone", "undo_changed_since", "undo_target_gone"}
# An undo once crashed on a joined copy, or left a playthrough in a removed game, in these.
SEEDS_THAT_FOUND_A_LOSS = (443, 456, 525, 608, 617, 786)


@dataclass(frozen=True)
class Snapshot:
    """What the owner sees of the grouping."""

    # By recording: the owner's own place, or None while a suggestion applies.
    places: dict[UUID, Any]
    # By recording: the playthrough that shows it, also when that is a suggestion.
    shown: dict[UUID, UUID | None]
    # By recording: the one it became part of.
    joined: dict[UUID, UUID | None]
    games: dict[UUID, UUID | None]
    # By playthrough: its game, name, place in the list, and whether it is in use.
    playthroughs: dict[UUID, tuple[Any, ...]]

    # Games that exist, also those that became part of another one that does.
    live_games: set[UUID]

    def playthrough_of(self, recording_id: UUID) -> UUID | None:
        place = self.places[recording_id]

        return UUID(place["playthrough_id"]) if place and place["playthrough_id"] else None

    def shown_in(self) -> dict[UUID, UUID]:
        """The playthrough of each recording that the owner put in one, copies left out."""
        return {
            recording_id: playthrough_id
            for recording_id, into_id in self.joined.items()
            if into_id is None and (playthrough_id := self.playthrough_of(recording_id)) is not None
        }

    def in_removed_playthrough(self) -> set[UUID]:
        return {item for item, found in self.shown_in().items() if not self.playthroughs[found][-1]}

    def in_removed_game(self) -> set[UUID]:
        """Playthroughs with the owner's grouping that no page shows."""
        holding = set(self.shown_in().values())

        return {
            item
            for item, (game_id, _, _, origin, in_use) in self.playthroughs.items()
            if in_use and game_id not in self.live_games and (origin == "owner" or item in holding)
        }

    def in_other_game(self) -> dict[UUID, UUID]:
        """By recording that the owner placed: its playthrough, when that belongs to another game."""
        return {
            item: found
            for item, found in self.shown_in().items()
            if self.games[item] not in (None, self.playthroughs[found][0])
        }

    def in_other_game_than_all_recordings(self) -> set[UUID]:
        """Playthroughs of which no recording has their game. One can hold two games: then the owner put
        them together, and a later undo parted the games again.
        """
        games: dict[UUID, set[UUID]] = {}

        for item, found in self.shown_in().items():
            if (game_id := self.games[item]) is not None:
                games.setdefault(found, set()).add(game_id)

        return {found for found, held in games.items() if self.playthroughs[found][0] not in held}

    def visible(self, recording_id: UUID) -> UUID:
        """The recording that shows this one."""
        while (into_id := self.joined[recording_id]) is not None:
            recording_id = into_id

        return recording_id


@dataclass
class Decision:
    name: str
    event_id: UUID
    before: Snapshot
    after: Snapshot
    is_undone: bool = False
    # Places that went back when a part was undone by itself.
    given_back: set[UUID] = field(default_factory=set)

    def changed_places(self) -> set[UUID]:
        """Without what was given back already."""
        changed = {item for item, place in self.after.places.items() if place != self.before.places[item]}

        return changed - self.given_back

    def not_back(self, now: Snapshot) -> set[UUID]:
        """Of the recordings that this decision took somewhere else: those that are not where they were. What
        became a copy since is where the recording that shows it is.
        """
        return {
            item
            for item, playthrough_id in self.before.shown.items()
            if playthrough_id is not None
            and self.before.joined[item] is None
            and (
                item in self.changed_joins()
                or self.after.places[item] != self.before.places[item]
                or self.after.shown[item] != playthrough_id
            )
            and now.shown[now.visible(item)] != playthrough_id
        }

    def moved_by_joining(self, before: Snapshot, now: Snapshot, placed_later: set[UUID]) -> set[UUID]:
        """What lost its playthrough because undoing a separation made it one recording again: a copy that
        the owner placed since, or the original that it went to.
        """
        copies = {item for item in self.changed_joins() if before.joined[item] != now.joined[item]}
        copies = {item for item in copies if now.joined[item] is not None}
        lost = {
            item
            for item in copies & placed_later
            if before.playthrough_of(item) not in (None, now.shown[now.visible(item)])
        }

        for item in {now.visible(copy) for copy in copies}:
            is_place_changed = self.after.places[item] != self.before.places[item]

            if not is_place_changed and before.shown[item] not in (None, now.shown[item]):
                lost.add(item)

        return lost

    def changed_joins(self) -> set[UUID]:
        return {item for item, into_id in self.after.joined.items() if into_id != self.before.joined[item]}


class Owner:
    """Takes random decisions, through the same functions as the app."""

    def __init__(
        self, library: Library, seed: int, *, is_small: bool = False, has_runs: bool = False
    ) -> None:
        """`is_small`: one game with few files, so that more decisions are about the same recordings.
        `has_runs`: also run folders, so that some playthroughs and places are suggestions.
        """
        self.library = library
        self.db = library.db
        self.random = random.Random(seed)
        self.decisions: list[Decision] = []
        self.has_renames = False
        self.files: list[Entry] = []

        self.is_small = is_small
        self.titles = GAMES[:1] if is_small else GAMES

        for game_number, game in enumerate(self.titles):
            for take in (1, 3) if is_small else (1, 2, 3):
                seconds = 600 * (game_number + 1) + 60 * take
                folders = ("", "Small/", "Small/Tiny/")[: 4 - take]

                # The lengths allow only neighbours to be paired, so that copies of copies are joined too.
                for step, folder in enumerate(folders):
                    path = f"2024/{game}/{folder}take {take}.mp4"
                    self.files.append(library.file(path, seconds=seconds + 0.8 * step))

            if has_runs:
                for take in (4, 5):
                    self.files.append(library.file(f"2024/{game}/Run A/take {take}.mp4", seconds=60 * take))

        library.refresh()
        self.db.commit()

    def snapshot(self) -> Snapshot:
        self.db.expire_all()
        recordings = self.db.scalars(select(Recording)).all()

        return Snapshot(
            places={item.id: read_field(item, OWN_PLACE) for item in recordings},
            shown={item.id: item.playthrough_id for item in recordings},
            joined={item.id: item.merged_into_id for item in recordings},
            games={item.id: item.game_id for item in recordings},
            playthroughs={
                item.id: (item.game_id, item.title, item.position, item.origin, item.removed_at is None)
                for item in self.db.scalars(select(Playthrough))
            },
            live_games=self._live_games(),
        )

    def _live_games(self) -> set[UUID]:
        games = {item.id: item for item in self.db.scalars(select(Game))}
        live: set[UUID] = set()

        for game in games.values():
            final = game

            while final.merged_into_id is not None:
                final = games[final.merged_into_id]

            if final.removed_at is None:
                live.add(game.id)

        return live

    # ------------------------------------------------------------ decisions

    def decide(self) -> Decision | None:
        """One random decision. None when it was not possible, for example without any playthrough."""
        options: list[tuple[Callable[[], UUID | None], int]] = [
            (self.make_playthrough, 5),
            (self.split, 3),
            (self.reorder, 3),
            (self.take_out, 2),
            (self.take_apart, 1),
            (self.add, 2),
            (self.merge, 3),
            (self.correct, 3),
            (self.end_correction, 2),
            (self.review, 1),
            (self.accept_copies, 2),
            (self.separate_copy, 1),
        ]

        if self.is_small:
            # What makes and removes games, and what joins and separates files.
            often = (
                self.make_playthrough,
                self.take_apart,
                self.merge,
                self.correct,
                self.accept_copies,
                self.separate_copy,
            )
            options = [(item, 6 if item in often else weight) for item, weight in options]

        action = self.random.choices([item for item, _ in options], [weight for _, weight in options])[0]
        before = self.snapshot()

        try:
            event_id = action()
            self.db.commit()
        except (Conflict, InvalidRequest):
            self.db.rollback()
            return None

        if event_id is None:
            return None

        decision = Decision(action.__name__, event_id, before, self.snapshot())
        assert not decision.after.in_removed_playthrough(), decision.name
        self._check_games(before, decision.after, decision.name)
        self.decisions.append(decision)

        return decision

    def make_playthrough(self) -> UUID | None:
        """Also regroups: the recordings may come from other playthroughs of the game."""
        game = self._game()
        members = [item for item in self._recordings() if item.game_id == game.id]

        return self._organise(game.id, [self._new_plan(self._some(members))]) if members else None

    def split(self) -> UUID | None:
        playthrough = self._playthrough()
        order = playthrough_order(self.db, playthrough.id) if playthrough else []

        if playthrough is None or len(order) < 2:
            return None

        at = self.random.randrange(1, len(order))
        plans = [self._plan(playthrough, order[:at]), self._new_plan(order[at:])]

        return self._organise(playthrough.game_id, plans)

    def reorder(self) -> UUID | None:
        playthrough = self._playthrough()

        if playthrough is None:
            return None

        order = playthrough_order(self.db, playthrough.id)
        self.random.shuffle(order)

        return self._organise(playthrough.game_id, [self._plan(playthrough, order)])

    def take_out(self) -> UUID | None:
        playthrough = self._playthrough()
        order = playthrough_order(self.db, playthrough.id) if playthrough else []

        if playthrough is None or not order:
            return None

        return self._organise(playthrough.game_id, [], ungrouped=self._some(order))

    def take_apart(self) -> UUID | None:
        playthrough = self._playthrough()

        return self._organise(playthrough.game_id, [], removed=[playthrough.id]) if playthrough else None

    def add(self) -> UUID | None:
        playthrough = self._playthrough()
        members = [item for item in self._recordings() if playthrough and item.game_id == playthrough.game_id]

        if playthrough is None or not members:
            return None

        return add_to_playthrough(
            self.db, playthrough.id, self._some(members), move=True, actor=OWNER
        ).event_id

    def merge(self) -> UUID | None:
        return merge_games(self.db, self._game().id, self._game().id, actor=OWNER).event_id

    def correct(self) -> UUID | None:
        if self.random.random() < 0.5:
            folder_id = self._file().parent_id
            assert folder_id is not None
            target = CorrectionTarget("folder", (folder_id,))
        else:
            target = CorrectionTarget("recording", tuple(self._some(self._recordings())))

        return correct_game(self.db, target, self._game_choice(), actor=OWNER).event_id

    def end_correction(self) -> UUID | None:
        rules = self.db.scalars(
            select(GameRule).where(GameRule.revoked_at.is_(None)).order_by(GameRule.created_at, GameRule.id)
        ).all()

        return (
            remove_correction(self.db, self.random.choice(rules).id, actor=OWNER).event_id if rules else None
        )

    def review(self) -> UUID | None:
        items = [
            ReviewItem(item, self.random.choice([None, self._game_choice()]))
            for item in self._some(self._recordings())
        ]

        return review_recordings(self.db, items, actor=OWNER).event_id

    def accept_copies(self) -> UUID | None:
        """Several at once, with a choice where the two files are in different playthroughs."""
        numbers = {entry.content_id: number for number, entry in enumerate(self.files)}
        candidates = self.db.scalars(select(CopyCandidate).where(CopyCandidate.state == "suggested")).all()
        ordered = sorted(
            candidates, key=lambda item: (numbers[item.content_id], numbers[item.other_content_id])
        )
        pairs = []

        for candidate in ordered[: self.random.randint(1, 4)]:
            options = [self._shown(candidate.content_id), self._shown(candidate.other_content_id)]
            pairs.append(AcceptedPair(candidate.id, self.random.choice(options).playthrough_id))

        return accept_pairs(self.db, pairs).event_id if pairs else None

    def separate_copy(self) -> UUID | None:
        content_id = self._file().content_id
        assert content_id is not None

        return separate(self.db, content_id).event_id

    def rename_a_folder(self) -> None:
        """As the next scan finds it, so not a decision."""
        path = f"2024/{self.random.choice(self.titles)}"
        folder = self.library.folder(path)
        old = folder.relative_path
        folder.name = f"{path.removeprefix('2024/')} {self.random.choice(['Remastered', 'Deluxe'])}"
        folder.relative_path = f"2024/{folder.name}"

        for entry in self.db.scalars(select(Entry).where(Entry.relative_path.startswith(f"{old}/"))):
            entry.relative_path = folder.relative_path + entry.relative_path.removeprefix(old)

        self.library.refresh()
        self.db.commit()
        self.has_renames = True

    # ------------------------------------------------------------ undo

    def undo(self, decision: Decision) -> bool:
        """Whether it was possible. Checks the rule in both cases."""
        before = self.snapshot()
        events_before = set(self.db.scalars(select(ActivityEvent.id)))
        self.db.commit()

        try:
            number = not_back(self.db, decision.event_id)
        except CannotUndo as error:
            self.db.rollback()
            # Every part may have been undone by itself.
            assert decision.name not in ONLY_PLACES or str(error) == "undo_already_undone"
            assert str(error) in REFUSED_FOR_A_RULE, decision.name
            assert self.snapshot() == before
            assert set(self.db.scalars(select(ActivityEvent.id))) == events_before
            return False

        after = self.snapshot()
        self._check_undone(decision, before, after)
        moved = decision.moved_by_joining(before, after, self._touched_after(decision))
        assert number == len(decision.not_back(after) | moved), (decision.name, self._story())
        decision.is_undone = True

        return True

    def undo_a_part(self, decision: Decision) -> bool:
        """One line of a decision. Whether it was possible."""
        undone = select(ActivityEvent.corrects_event_id).where(ActivityEvent.corrects_event_id.is_not(None))
        parts = self.db.scalars(
            select(ActivityEvent.id)
            .where(ActivityEvent.parent_event_id == decision.event_id, ActivityEvent.id.not_in(undone))
            .order_by(ActivityEvent.occurred_at, ActivityEvent.id)
        ).all()

        # One acceptance can move an original twice, and then a part goes back to a place in between.
        if not parts or decision.name == "accept_copies":
            return False

        before = self.snapshot()
        part = self.db.get_one(ActivityEvent, self.random.choice(parts))
        target_id = UUID(part.target_id) if part.target_type == "recording" and part.target_id else None
        self.db.commit()

        try:
            number = not_back(self.db, part.id)
        except CannotUndo:
            self.db.rollback()
            assert decision.name not in ONLY_PLACES
            assert self.snapshot() == before
            return False

        after = self.snapshot()
        changed = {item for item, place in after.places.items() if place != before.places[item]}
        story = (decision.name, self._story())
        assert changed <= decision.changed_places(), story
        assert not changed & self._touched_after(decision), story
        assert all(after.places[item] == decision.before.places[item] for item in changed), story
        self._check_grouping(before, after, story)
        self._check_new_mismatches(decision, before, after, story)

        if target_id in decision.changed_places() and decision.before.joined[target_id] is None:
            assert number == (target_id in decision.not_back(after)), story

        decision.given_back |= changed

        return True

    def _touched_after(self, decision: Decision) -> set[UUID]:
        """The places that a later decision changed, as far as it still stands."""
        later = self.decisions[self.decisions.index(decision) + 1 :]

        return {item for other in later if not other.is_undone for item in other.changed_places()}

    def _story(self) -> list[str]:
        return [f"{'undone ' if item.is_undone else ''}{item.name}" for item in self.decisions]

    def _check_grouping(self, before: Snapshot, after: Snapshot, story: object) -> None:
        # Every playthrough can be reached from the page of a game.
        assert not after.in_removed_game(), story

        # No playthrough goes while it holds recordings, and none comes back in one that is gone.
        assert not after.in_removed_playthrough(), story

        self._check_games(before, after, story)

    def _check_games(self, before: Snapshot, after: Snapshot, story: object) -> None:
        """A playthrough has the game of its recordings. Only a renamed folder can part them, or a decision
        (`story` is its name) that divides a playthrough which holds two games.
        """
        for item, found in after.shown.items():
            if found is not None and after.joined[item] is None and after.places[item] is None:
                assert after.games[item] == after.playthroughs[found][0], story

        apart = after.in_other_game_than_all_recordings() - before.in_other_game_than_all_recordings()
        placed_before = before.shown_in()

        for item, found in after.shown_in().items():
            earlier = placed_before.get(item)

            was_apart = earlier is not None and before.games[item] != before.playthroughs[earlier][0]

            if was_apart and isinstance(story, str):
                apart.discard(found)

        assert not apart, story

    def _check_undone(self, decision: Decision, before: Snapshot, after: Snapshot) -> None:
        places, joins = decision.changed_places(), decision.changed_joins()
        touched = self._touched_after(decision)
        story = (decision.name, self._story())

        for item in before.places:
            expected_join = (decision.before if item in joins else before).joined[item]
            assert after.joined[item] == expected_join, story

        # What the owner placed later is shown in the same playthrough, also as part of another recording,
        # unless the owner placed that one later too.
        placed_later = {item: found for item, found in before.shown_in().items() if item in touched}

        for item, playthrough_id in placed_later.items():
            shown = after.visible(item)
            assert after.shown[shown] == placed_later.get(shown, playthrough_id), story

        joined_again = {after.visible(item) for item in joins if after.joined[item] is not None}
        separated = {item for item in joins if after.joined[item] is None}

        # Of the other places, only those that the decision changed can go back, and exactly as they were.
        for item in before.places.keys() - joined_again:
            options = [before.places[item]]

            if item in places - touched:
                options.append(decision.before.places[item])

            if item in separated:
                options.append(None)

            assert after.places[item] in options, story

        self._check_grouping(before, after, story)
        self._check_new_mismatches(decision, before, after, story)

    def _check_new_mismatches(
        self, decision: Decision, before: Snapshot, after: Snapshot, story: object
    ) -> None:
        """No recording is newly in a playthrough of another game, unless the owner grouped it across games
        that the undone decision had brought together, or it returns to others of its game that are there.
        """
        placed_before, already = before.shown_in(), before.in_other_game()

        for item, found in after.in_other_game().items():
            if already.get(item) == found:
                continue

            game_id = after.games[item]
            others = {
                other
                for other, playthrough_id in after.shown_in().items()
                if playthrough_id == found and placed_before.get(other) == found and other != item
            }

            if placed_before.get(item) != found:
                assert game_id in {after.games[other] for other in others}, story
                continue

            # It stayed where it is. Then the undo parted the games, by its own rule.
            own_games = [
                snapshot.playthroughs[found][0] if found in snapshot.playthroughs else None
                for snapshot in (decision.before, decision.after)
            ]
            # After a rename no recording may have the game from before, and then it goes with most of them.
            is_playthrough_parted = own_games[0] != own_games[1] and (
                own_games[0] == after.playthroughs[found][0] or self.has_renames
            )
            assert before.games[item] != game_id or is_playthrough_parted, story

    # ------------------------------------------------------------ choices

    def _game(self) -> Game:
        games = self.db.scalars(
            select(Game)
            .where(Game.merged_into_id.is_(None), Game.removed_at.is_(None))
            .order_by(Game.created_at, Game.id)
        ).all()

        return self.random.choice(games)

    def _game_choice(self) -> GameChoice:
        """One of the games, or sometimes none or a new one."""
        if self.random.random() < 0.15:
            return GameChoice()

        if self.random.random() < (0.6 if self.is_small else 0.3):
            return GameChoice(new_title=f"Glass Harbour {len(self.decisions)}")

        return GameChoice(self._game().id)

    def _file(self) -> Entry:
        return self.random.choice(self.files)

    def _shown(self, content_id: UUID | None) -> Recording:
        return self.db.scalars(
            select(Recording)
            .join(Rendition, Rendition.recording_id == Recording.id)
            .where(Rendition.content_id == content_id)
        ).one()

    def _recordings(self) -> list[Recording]:
        """In the order of the files, so that a seed always gives the same sequence."""
        return list(dict.fromkeys(self._shown(entry.content_id) for entry in self.files))

    def _playthrough(self) -> Playthrough | None:
        found = self.db.scalars(
            select(Playthrough)
            .where(Playthrough.removed_at.is_(None))
            .order_by(Playthrough.created_at, Playthrough.id)
        ).all()

        return self.random.choice(found) if found else None

    def _some(self, items: list[Any]) -> list[UUID]:
        chosen = self.random.sample(items, self.random.randint(1, len(items)))

        return [item if isinstance(item, UUID) else item.id for item in chosen]

    def _plan(self, playthrough: Playthrough, order: list[UUID]) -> PlaythroughPlan:
        return PlaythroughPlan(playthrough.id, playthrough.title, tuple(order))

    def _new_plan(self, order: list[UUID]) -> PlaythroughPlan:
        return PlaythroughPlan(None, f"Run {len(self.decisions)}", tuple(order))

    def _organise(
        self,
        game_id: UUID,
        plans: list[PlaythroughPlan],
        *,
        removed: list[UUID] | None = None,
        ungrouped: list[UUID] | None = None,
    ) -> UUID:
        # The page sends every playthrough that it shows, so the positions of the others stay the same.
        planned = {plan.id for plan in plans} | set(removed or [])
        others = [
            self._plan(item, playthrough_order(self.db, item.id))
            for item in playthroughs_of(self.db, game_id)
            if item.id not in planned
        ]
        placed = {item for plan in plans for item in plan.recording_ids} | set(ungrouped or [])
        others = [
            PlaythroughPlan(
                plan.id, plan.title, tuple(item for item in plan.recording_ids if item not in placed)
            )
            for plan in others
            if placed & set(plan.recording_ids)
        ]

        return save_organisation(
            self.db,
            game_id,
            revision=organisation_revision(self.db, game_id),
            playthroughs=[*others, *plans],
            removed_ids=removed or [],
            ungrouped_ids=ungrouped or [],
            actor=OWNER,
        ).event_id


@pytest.mark.parametrize("seed", [*range(30), 64, 30045])
def test_an_undo_only_changes_places_that_its_decision_changed(library: Library, seed: int):
    """Undone in any order. In every third sequence, folders are renamed as well."""
    owner = Owner(library, seed)
    renames = seed % 3 == 0

    for _ in range(DECISIONS_PER_SEQUENCE):
        if renames and owner.random.random() < 0.1:
            owner.rename_a_folder()

        owner.decide()
        standing = [item for item in owner.decisions if not item.is_undone]

        if not standing or owner.random.random() > 0.5:
            continue

        owner.undo(owner.random.choice(standing))


@pytest.mark.parametrize("seed", [*range(200, 220), 10036, 41042, *SEEDS_THAT_FOUND_A_LOSS])
def test_decisions_about_the_same_recordings_are_undone_in_any_order(library: Library, seed: int):
    """Few files, so that later decisions build on earlier ones, such as copies of copies."""
    owner = Owner(library, seed, is_small=True)

    for _ in range(12):
        owner.decide()

    # Twice: what was refused can be possible once another decision is undone.
    for _ in range(2):
        standing = [item for item in owner.decisions if not item.is_undone]
        owner.random.shuffle(standing)

        for decision in standing:
            owner.undo(decision)


@pytest.mark.parametrize("seed", [*range(300, 330), 5050, 21121, 41116])
def test_suggested_playthroughs_and_single_parts_keep_the_rule(library: Library, seed: int):
    """A part can be undone by itself, so a suggested playthrough can hold places of the owner."""
    owner = Owner(library, seed, is_small=seed % 2 == 0, has_runs=True)

    for _ in range(DECISIONS_PER_SEQUENCE):
        owner.decide()
        standing = [item for item in owner.decisions if not item.is_undone]

        if not standing or owner.random.random() > 0.7:
            continue

        decision = owner.random.choice(standing)

        if owner.random.random() < 0.6:
            owner.undo_a_part(decision)
        else:
            owner.undo(decision)


@pytest.mark.parametrize("has_runs", [False, True])
@pytest.mark.parametrize("seed", [*range(100, 112), 2043])
def test_undoing_everything_newest_first_goes_back_to_the_start(library: Library, seed: int, has_runs: bool):
    """Nothing is refused or left behind without a newer change."""
    owner = Owner(library, seed, has_runs=has_runs)
    start = owner.snapshot()

    for _ in range(DECISIONS_PER_SEQUENCE):
        owner.decide()

    for decision in reversed(owner.decisions):
        assert owner.undo(decision), decision.name
        now = owner.snapshot()
        assert now.places == decision.before.places
        assert not decision.not_back(now), decision.name

    assert (owner.snapshot().places, owner.snapshot().games) == (start.places, start.games)
