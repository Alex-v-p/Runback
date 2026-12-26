"""Taking decisions back: what undo restores, what it leaves, and when it has to refuse."""

from typing import Literal
from uuid import UUID

import pytest
from sqlalchemy import select

from runback.activity import safety
from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.activity.undo import recordings_not_back
from runback.core.errors import NotFound
from runback.games.companions import LinkTarget, add_link
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    correct_game,
    merge_games,
    remove_correction,
)
from runback.games.models import CopyCandidate, Playthrough, Recording, Rendition
from runback.games.pairs import ALIGNMENT_JOB, AcceptedPair, accept_pairs, confirm_alignment, separate
from runback.games.playthroughs import (
    PlaythroughPlan,
    add_to_playthrough,
    clear_recording_date,
    organisation_revision,
    rename_recording,
    save_organisation,
    set_recording_date,
)
from runback.games.reading import get_playthrough_detail, playthrough_order
from runback.jobs.models import Job
from runback.sources.models import Entry
from tests.games.library import CannotUndo, Library, not_back, refused_undo, undo
from tests.games.test_games_owner import DATE_IN_NAME, OWN_DATE


def group(library: Library, title: str, game: str, *entries: Entry) -> tuple[Playthrough, UUID]:
    """A new playthrough by the owner, and the event."""
    game_id = library.game(game).id
    saved = save_organisation(
        library.db,
        game_id,
        revision=organisation_revision(library.db, game_id),
        playthroughs=[PlaythroughPlan(None, title, tuple(library.recording(entry).id for entry in entries))],
        removed_ids=(),
        ungrouped_ids=(),
        actor=OWNER,
    )
    playthrough = library.db.scalars(select(Playthrough).where(Playthrough.title == title)).one()

    return playthrough, saved.event_id


def organise(
    library: Library, playthrough: Playthrough, order: tuple[UUID, ...], ungrouped: tuple[UUID, ...] = ()
) -> UUID:
    """Gives a playthrough these recordings in this order, and returns the event."""
    return save_organisation(
        library.db,
        playthrough.game_id,
        revision=organisation_revision(library.db, playthrough.game_id),
        playthroughs=[PlaythroughPlan(playthrough.id, playthrough.title, order)],
        removed_ids=(),
        ungrouped_ids=ungrouped,
        actor=OWNER,
    ).event_id


def take_apart(library: Library, playthrough: Playthrough) -> UUID:
    return save_organisation(
        library.db,
        playthrough.game_id,
        revision=organisation_revision(library.db, playthrough.game_id),
        playthroughs=(),
        removed_ids=(playthrough.id,),
        ungrouped_ids=(),
        actor=OWNER,
    ).event_id


def rendition(library: Library, entry: Entry) -> Rendition:
    return library.db.scalars(select(Rendition).where(Rendition.content_id == entry.content_id)).one()


def rename_folder(library: Library, path: str, name: str, *files: Entry) -> None:
    """As a scan leaves it: the folder and what is in it keep their ids."""
    folder = library.folder(path)
    folder.name = name
    folder.relative_path = f"{path.rpartition('/')[0]}/{name}"

    for entry in files:
        entry.relative_path = folder.relative_path + entry.relative_path.removeprefix(path)

    library.db.flush()


def part_about(library: Library, decision_id: UUID, target_id: UUID) -> UUID:
    """The line in history about one recording or playthrough of a decision."""
    return library.db.scalars(
        select(ActivityEvent.id).where(
            ActivityEvent.parent_event_id == decision_id, ActivityEvent.target_id == str(target_id)
        )
    ).one()


def candidate_id(library: Library, original: Entry, copy: Entry) -> UUID:
    """The suggestion for exactly these two files."""
    return library.db.scalars(
        select(CopyCandidate.id).where(
            CopyCandidate.content_id == original.content_id,
            CopyCandidate.other_content_id == copy.content_id,
        )
    ).one()


def accept(library: Library, original: Entry, copy: Entry) -> UUID:
    return accept_pairs(library.db, [AcceptedPair(candidate_id(library, original, copy))]).event_id


def checks_queued(library: Library) -> set[str | None]:
    return set(library.db.scalars(select(Job.target_id).where(Job.kind == ALIGNMENT_JOB)))


@pytest.fixture
def chain(library: Library) -> dict[str, Entry]:
    """Three versions of which the lengths allow only neighbours to be paired: `far`, `middle`, `near`."""
    files = {
        "far": library.file("2024/Moon Ink/take 1.mp4", seconds=600),
        "middle": library.file("2024/Moon Ink/Small/take 1.mp4", seconds=600.8),
        "near": library.file("2024/Moon Ink/Small/Tiny/take 1.mp4", seconds=601.6),
    }
    library.refresh()

    return files


# ---------------------------------------------------------------- dates


def test_removing_the_owners_date_can_be_undone_also_after_a_scan(library: Library):
    entry = library.file("2024/Moon Ink/2024-12-30 20-00-00.mp4", seconds=60)
    library.refresh()
    recording = library.recording(entry)
    set_recording_date(library.db, recording.id, OWN_DATE, "day", actor=OWNER)
    saved = clear_recording_date(library.db, recording.id, actor=OWNER)
    entry.name, entry.relative_path = "2024-12-29.mp4", "2024/Moon Ink/2024-12-29.mp4"
    library.refresh()

    undo(library.db, saved.event_id)

    assert (recording.recorded_local, recording.recorded_origin) == (OWN_DATE, "owner")


def test_undoing_the_owners_date_brings_the_date_in_the_name_back(library: Library):
    entry = library.file("2024/Moon Ink/2024-12-30 20-00-00.mp4", seconds=60)
    library.refresh()
    recording = library.recording(entry)
    saved = set_recording_date(library.db, recording.id, OWN_DATE, "day", actor=OWNER)

    undo(library.db, saved.event_id)

    assert (recording.recorded_local, recording.recorded_origin) == (DATE_IN_NAME, "file_name")


# ---------------------------------------------------------------- playthroughs


def test_a_folder_correction_is_undone_with_the_owners_playthrough(library: Library):
    """The recording leaves the owner's playthrough and is suggested for the run folder meanwhile."""
    entry = library.file("2024/Moon Ink/Run A/take 1.mp4", seconds=60)
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", entry)
    target = CorrectionTarget("folder", (library.folder("2024/Moon Ink/Run A").id,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    recording = library.recording(entry)
    assert saved.left_playthroughs == [recording.id]
    assert recording.playthrough_id not in (None, mine.id)

    undo(library.db, saved.event_id)

    assert library.title(entry) == "Moon Ink"
    assert playthrough_order(library.db, mine.id) == [recording.id]


def test_a_new_game_that_is_linked_since_is_not_undone(library: Library):
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    guide = library.file("guide.pdf")
    library.refresh()
    target = CorrectionTarget("recording", (library.recording(entry).id,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    link = add_link(library.db, guide.id, LinkTarget("game", library.game("Paper Summit").id))

    with pytest.raises(CannotUndo):
        undo(library.db, saved.event_id)

    undo(library.db, link.event_id)
    undo(library.db, saved.event_id)
    assert library.title(entry) == "Moon Ink"


def test_a_playthrough_in_a_new_game_goes_along_when_the_game_goes(library: Library):
    """It was made after the correction, so it stays, with the game that its recording has then."""
    db = library.db
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("recording", (library.recording(entry).id,))
    saved = correct_game(db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    mine, _ = group(library, "Mine", "Paper Summit", entry)
    paper_summit = library.game("Paper Summit")

    undone = undo(db, saved.event_id)

    assert recordings_not_back(undone) == 0
    assert paper_summit.removed_at is not None
    assert mine.game_id == library.game("Moon Ink").id
    assert playthrough_order(db, mine.id) == [library.recording(entry).id]
    assert (undone.changes or {})[f"playthrough:{mine.id}.game_id"] == {
        "before": str(paper_summit.id),
        "after": str(mine.game_id),
    }


@pytest.mark.parametrize("is_empty", [False, True])
def test_a_new_game_stays_when_its_playthrough_can_go_nowhere_else(library: Library, is_empty: bool):
    """The recording has no game of its own, and the playthrough was made later."""
    db = library.db
    entry = library.file("take 1.mp4", seconds=60)
    library.refresh()
    recording = library.recording(entry)
    target = CorrectionTarget("recording", (recording.id,))
    saved = correct_game(db, target, GameChoice(new_title="Glass Harbour"), actor=OWNER)
    mine, _ = group(library, "Mine", "Glass Harbour", entry)

    if is_empty:
        organise(library, mine, (), ungrouped=(recording.id,))

    undone = undo(db, saved.event_id)

    assert recording.game_id is None
    assert get_playthrough_detail(db, mine.id).game.title == "Glass Harbour"
    assert playthrough_order(db, mine.id) == ([] if is_empty else [recording.id])
    assert "Glass Harbour” stays" in undone.summary


def test_a_new_playthrough_with_recordings_added_later_stays(library: Library):
    db = library.db
    first = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    second = library.file("2024/Moon Ink/take 2.mp4", seconds=60)
    library.refresh()
    mine, grouped = group(library, "Mine", "Moon Ink", first)
    add_to_playthrough(db, mine.id, [library.recording(second).id], move=False, actor=OWNER)

    assert not_back(db, grouped) == 0

    assert library.recording(first).playthrough_id is None
    assert mine.removed_at is None
    assert playthrough_order(db, mine.id) == [library.recording(second).id]


def test_undoing_a_merge_leaves_what_the_owner_grouped_since(library: Library):
    """The merge did not change that grouping, so it is not for its undo to take apart."""
    db = library.db
    first = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    second = library.file("2024/Paper Summit/take 2.mp4", seconds=60)
    library.refresh()
    merged = merge_games(db, library.game("Paper Summit").id, library.game("Moon Ink").id, actor=OWNER)
    both, _ = group(library, "Both", "Moon Ink", first, second)
    order = playthrough_order(db, both.id)

    undo(db, merged.event_id)

    assert library.title(second) == "Paper Summit"
    assert playthrough_order(db, both.id) == order
    assert [step.recording.id for step in get_playthrough_detail(db, both.id).recordings] == order


@pytest.mark.parametrize("seen", [True, False], ids=["refreshed", "not yet refreshed"])
def test_a_renamed_folder_keeps_its_playthrough_through_other_decisions(library: Library, seen: bool):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    other = library.file("2024/Paper Summit/take 9.mp4", seconds=60)
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = [library.recording(entry).id for entry in takes]
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)

    if seen:
        library.refresh()

    target = CorrectionTarget("recording", (library.recording(other).id,))
    saved = correct_game(db, target, GameChoice(new_title="Orchid Circuit"), actor=OWNER)
    assert saved.left_playthroughs == []
    assert library.recording_title(takes[0]) == "Moon Ink Remastered"
    assert playthrough_order(db, mine.id) == order

    undo(db, saved.event_id)
    assert playthrough_order(db, mine.id) == order

    # Bringing the two games together repairs it, and undoing that costs nothing either.
    renamed, original = library.game("Moon Ink Remastered"), library.game("Moon Ink")
    merged = merge_games(db, renamed.id, original.id, actor=OWNER)
    assert {library.recording(entry).game_id for entry in takes} == {mine.game_id} == {original.id}
    assert playthrough_order(db, mine.id) == order

    undo(db, merged.event_id)
    assert playthrough_order(db, mine.id) == order


@pytest.mark.parametrize(
    "later", ["new order", "new order undone", "removal undone", "split", "taken apart and regrouped"]
)
def test_what_the_owner_did_with_a_playthrough_since_a_merge_does_not_empty_it(library: Library, later: str):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60 * number) for number in (1, 2, 3)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = [library.recording(entry).id for entry in takes]
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)
    library.refresh()
    renamed, original = library.game("Moon Ink Remastered"), library.game("Moon Ink")
    merged = merge_games(db, renamed.id, original.id, actor=OWNER)
    expected: dict[UUID, list[UUID]] = {}

    if later == "new order":
        order = [order[1], order[0], order[2]]
        organise(library, mine, tuple(order))
    elif later == "new order undone":
        undo(db, organise(library, mine, tuple(reversed(order))))
    elif later == "split":
        other, _ = group(library, "B", "Moon Ink", takes[2])
        expected = {mine.id: order[:2], other.id: order[2:]}
    elif later == "taken apart and regrouped":
        take_apart(library, mine)
        other, _ = group(library, "B", "Moon Ink", *reversed(takes))
        expected = {mine.id: [], other.id: order[::-1]}
    else:
        undo(db, organise(library, mine, tuple(order[:2]), ungrouped=(order[2],)))

    undo(db, merged.event_id)

    assert library.recording_title(takes[0]) == "Moon Ink Remastered"

    for playthrough_id, recording_ids in (expected or {mine.id: order}).items():
        assert playthrough_order(db, playthrough_id) == recording_ids


def test_a_correction_undone_after_a_rename_brings_the_playthrough_back(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = playthrough_order(db, mine.id)
    target = CorrectionTarget("folder", (library.folder("2024/Moon Ink").id,))
    saved = correct_game(db, target, GameChoice(new_title="Orchid Circuit"), actor=OWNER)
    assert len(saved.left_playthroughs) == 2
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)

    undo(db, saved.event_id)

    assert library.recording_title(takes[0]) == "Moon Ink Remastered"
    assert playthrough_order(db, mine.id) == order


def test_a_playthrough_taken_apart_before_a_rename_comes_back_whole(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = playthrough_order(db, mine.id)
    removed_event_id = take_apart(library, mine)
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)

    undo(db, removed_event_id)

    assert playthrough_order(db, mine.id) == order


def test_a_place_does_not_come_back_when_the_games_were_split_since(library: Library):
    """The game is only suggested by the folder, but it differs because of what the owner decided."""
    db = library.db
    first = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    second = library.file("2024/Paper Summit/take 2.mp4", seconds=60)
    library.refresh()
    merged = merge_games(db, library.game("Paper Summit").id, library.game("Moon Ink").id, actor=OWNER)
    both, _ = group(library, "Both", "Moon Ink", first, second)
    kept, other = library.recording(first), library.recording(second)
    taken_out = organise(library, both, (kept.id,), ungrouped=(other.id,))
    undo(db, merged.event_id)

    undone = undo(db, taken_out)

    assert other.game_origin == "suggested"
    assert playthrough_order(db, both.id) == [kept.id]
    assert recordings_not_back(undone) == 1
    assert "1 recording is not back" in undone.summary


def regroup(library: Library, game: str, orders: dict[UUID, tuple[Entry, ...]], *ungrouped: Entry) -> UUID:
    """Gives several playthroughs of a game their recordings in one decision, and returns the event."""
    game_id = library.game(game).id
    plans = [
        PlaythroughPlan(
            playthrough_id,
            library.db.get_one(Playthrough, playthrough_id).title,
            tuple(library.recording(entry).id for entry in entries),
        )
        for playthrough_id, entries in orders.items()
    ]

    return save_organisation(
        library.db,
        game_id,
        revision=organisation_revision(library.db, game_id),
        playthroughs=plans,
        removed_ids=(),
        ungrouped_ids=tuple(library.recording(entry).id for entry in ungrouped),
        actor=OWNER,
    ).event_id


def test_a_place_does_not_come_back_next_to_a_recording_that_cannot_leave(library: Library):
    """Two recordings changed places. One does not fit where it was, so the other cannot return either."""
    db = library.db
    x = library.file("2024/Moon Ink/x.mp4", seconds=60)
    y, z = (library.file(f"2024/Paper Summit/{name}.mp4", seconds=60) for name in "yz")
    library.refresh()
    first, _ = group(library, "P", "Moon Ink", x)
    second, _ = group(library, "Q", "Paper Summit", y)
    moon_ink, paper_summit = library.game("Moon Ink"), library.game("Paper Summit")
    merged = merge_games(db, moon_ink.id, paper_summit.id, actor=OWNER)
    swapped = regroup(library, "Paper Summit", {first.id: (y,), second.id: (x,)})
    add_to_playthrough(db, first.id, [library.recording(z).id], move=False, actor=OWNER)
    undo(db, merged.event_id)
    assert (first.game_id, second.game_id) == (paper_summit.id, moon_ink.id)

    assert not_back(db, swapped) == 2

    assert (first.game_id, second.game_id) == (paper_summit.id, moon_ink.id)
    assert playthrough_order(db, first.id) == [library.recording(entry).id for entry in (y, z)]
    assert playthrough_order(db, second.id) == [library.recording(x).id]


def test_a_place_does_not_come_back_next_to_one_that_is_not_suggested_any_more(library: Library):
    db = library.db
    x = library.file("2024/Moon Ink/Run A/x.mp4", seconds=60)
    y = library.file("2024/Paper Summit/y.mp4", seconds=60)
    library.refresh()
    run = db.scalars(select(Playthrough)).one()
    mine, _ = group(library, "Q", "Paper Summit", y)
    moon_ink = library.game("Moon Ink")
    merged = merge_games(db, moon_ink.id, library.game("Paper Summit").id, actor=OWNER)
    replaced = regroup(library, "Paper Summit", {mine.id: (x,)}, y)
    take_apart(library, run)
    undo(db, merged.event_id)
    assert mine.game_id == moon_ink.id

    assert not_back(db, replaced) == 2

    assert mine.game_id == moon_ink.id
    assert playthrough_order(db, mine.id) == [library.recording(x).id]
    assert library.recording(y).playthrough_id is None


@pytest.mark.parametrize("first_link", ["merge", "correction"])
def test_a_place_does_not_come_back_when_a_chain_of_games_was_split_since(library: Library, first_link: str):
    """Neither of the two decisions that ended explains the other game by itself."""
    db = library.db
    first = library.file("2024/Orchid Circuit/take 1.mp4", seconds=60)
    second = library.file("2024/Paper Summit/take 2.mp4", seconds=60)
    library.file("2024/Moon Ink/take 3.mp4", seconds=60)
    library.refresh()
    paper_summit, moon_ink = library.game("Paper Summit"), library.game("Moon Ink")

    if first_link == "merge":
        linked = merge_games(db, paper_summit.id, moon_ink.id, actor=OWNER).event_id
    else:
        target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
        linked = correct_game(db, target, GameChoice(moon_ink.id), actor=OWNER).event_id

    merged = merge_games(db, moon_ink.id, library.game("Orchid Circuit").id, actor=OWNER).event_id
    both, _ = group(library, "Both", "Orchid Circuit", first, second)
    kept, other = library.recording(first), library.recording(second)
    taken_out = organise(library, both, (kept.id,), ungrouped=(other.id,))
    undo(db, merged)
    undo(db, linked)
    assert library.recording_title(second) == "Paper Summit"

    assert not_back(db, taken_out) == 1

    assert playthrough_order(db, both.id) == [kept.id]


@pytest.mark.parametrize("ended", ["removed", "undone"])
def test_a_place_does_not_come_back_when_a_correction_ended_since(library: Library, ended: str):
    db = library.db
    first = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    second = library.file("2024/Paper Summit/take 2.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(library.game("Moon Ink").id), actor=OWNER)
    both, _ = group(library, "Both", "Moon Ink", first, second)
    kept, other = library.recording(first), library.recording(second)
    taken_out = organise(library, both, (kept.id,), ungrouped=(other.id,))

    if ended == "removed":
        remove_correction(db, corrected.rule_ids[0], actor=OWNER)
    else:
        undo(db, corrected.event_id)

    assert not_back(db, taken_out) == 1

    assert library.recording_title(second) == "Paper Summit"
    assert playthrough_order(db, both.id) == [kept.id]


def test_a_place_does_not_come_back_in_a_playthrough_that_was_taken_apart(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    first, second = (library.recording(entry).id for entry in takes)
    taken_out = organise(library, mine, (first,), ungrouped=(second,))
    removed = take_apart(library, mine)

    assert not_back(db, taken_out) == 1
    assert library.recording(takes[1]).playthrough_id is None

    undo(db, removed)
    assert playthrough_order(db, mine.id) == [first]


def test_undoing_that_a_playthrough_was_made_takes_its_recordings_out(library: Library):
    """Only the part about the playthrough itself. A recording that was added later stays in it."""
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2, 3)]
    library.refresh()
    mine, grouped = group(library, "Mine", "Moon Ink", *takes[:2])
    other, grouped_too = group(library, "Other", "Moon Ink", takes[2])

    assert not_back(db, part_about(library, grouped_too, other.id)) == 0
    assert other.removed_at is not None
    assert library.recording(takes[2]).playthrough_id is None

    added = library.recording(takes[2]).id
    add_to_playthrough(db, mine.id, [added], move=False, actor=OWNER)
    undo(db, part_about(library, grouped, mine.id))
    assert mine.removed_at is None
    assert playthrough_order(db, mine.id) == [added]


def test_one_recording_does_not_go_back_while_its_correction_stands(library: Library):
    """Trying that does not keep it from coming back with the whole decision."""
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2, 3)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = playthrough_order(db, mine.id)
    target = CorrectionTarget("folder", (library.folder("2024/Moon Ink").id,))
    saved = correct_game(db, target, GameChoice(new_title="Orchid Circuit"), actor=OWNER)

    assert not_back(db, part_about(library, saved.event_id, order[0])) == 1
    assert playthrough_order(db, mine.id) == []

    assert not_back(db, saved.event_id) == 0
    assert playthrough_order(db, mine.id) == order


def test_a_playthrough_that_a_correction_empties_goes_and_comes_back(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = playthrough_order(db, mine.id)
    corrected = []

    for recording_id in order:
        assert mine.removed_at is None
        target = CorrectionTarget("recording", (recording_id,))
        corrected.append(correct_game(db, target, GameChoice(new_title=f"Game {recording_id}"), actor=OWNER))

    assert mine.removed_at is not None

    undo(db, corrected[1].event_id)
    assert mine.removed_at is None
    assert playthrough_order(db, mine.id) == order[1:]

    undo(db, corrected[0].event_id)
    assert playthrough_order(db, mine.id) == order


def test_an_older_correction_of_the_same_recording_is_undone_without_the_newer_one(library: Library):
    """Each correction is a rule of its own, and the newer one keeps applying."""
    db = library.db
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("recording", (library.recording(entry).id,))
    older = correct_game(db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    newer = correct_game(db, target, GameChoice(new_title="Orchid Circuit"), actor=OWNER)

    undo(db, older.event_id)
    assert library.recording_title(entry) == "Orchid Circuit"

    undo(db, newer.event_id)
    assert library.recording_title(entry) == "Moon Ink"


def test_undoing_a_new_order_after_a_rename_keeps_the_playthrough(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    order = [library.recording(entry).id for entry in takes]
    reordered = organise(library, mine, tuple(reversed(order)))
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)

    undo(db, reordered)

    assert playthrough_order(db, mine.id) == order


def test_undoing_a_removal_after_a_rename_puts_the_recording_back(library: Library):
    """The others stayed, so this one belongs with them as much as before."""
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    first, second = (library.recording(entry).id for entry in takes)
    taken_out = organise(library, mine, (first,), ungrouped=(second,))
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *takes)

    undo(db, taken_out)

    assert playthrough_order(db, mine.id) == [first, second]


def test_many_recordings_can_leave_their_playthrough_at_once(
    library: Library, monkeypatch: pytest.MonkeyPatch
):
    """More than one history event may hold; the limit is lower here than in the app."""
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in range(12)]
    others = [library.file(f"2024/Paper Summit/part {number}.mp4", seconds=60) for number in range(12)]
    library.refresh()
    merged = merge_games(db, library.game("Paper Summit").id, library.game("Moon Ink").id, actor=OWNER)
    mine, _ = group(library, "Mine", "Moon Ink", *takes, *others)
    order = playthrough_order(db, mine.id)
    monkeypatch.setattr(safety, "MAX_JSON_BYTES", 1500)

    target = CorrectionTarget("folder", (library.folder("2024/Moon Ink").id,))
    saved = correct_game(db, target, GameChoice(new_title="Orchid Circuit"), actor=OWNER)
    assert len(saved.left_playthroughs) == 12

    undo(db, saved.event_id)
    assert playthrough_order(db, mine.id) == order

    # The merge is older than the playthrough, so taking it back does not touch that.
    undo(db, merged.event_id)
    assert playthrough_order(db, mine.id) == order


@pytest.mark.parametrize("is_gone", [False, True], ids=["present", "file gone"])
@pytest.mark.parametrize("scope", ["recording", "folder"])
def test_a_place_does_not_come_back_when_the_game_changed_since(
    library: Library, scope: Literal["recording", "folder"], is_gone: bool
):
    """The owner took it out, and said later that it is another game."""
    db = library.db
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", entry)
    recording = library.recording(entry)
    taken_out = save_organisation(
        db,
        mine.game_id,
        revision=organisation_revision(db, mine.game_id),
        playthroughs=(),
        removed_ids=(),
        ungrouped_ids=(recording.id,),
        actor=OWNER,
    )
    target_id = recording.id if scope == "recording" else library.folder("2024/Moon Ink").id
    target = CorrectionTarget(scope, (target_id,))
    correct_game(db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)

    if is_gone:
        entry.presence = "missing"
        library.refresh()

    assert not_back(db, taken_out.event_id) == 1

    assert recording.playthrough_id is None


def test_undoing_an_older_addition_leaves_the_newer_one(library: Library):
    db = library.db
    names = ("Run A/take 1", "Run A/take 2", "take 3", "take 4")
    files = [library.file(f"2024/Moon Ink/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    suggested = db.scalars(select(Playthrough)).one()
    first = add_to_playthrough(db, suggested.id, [order[2]], move=False, actor=OWNER)
    second = add_to_playthrough(db, suggested.id, [order[3]], move=False, actor=OWNER)

    assert not_back(db, first.event_id) == 0

    # Still the owner's playthrough, because of the newer recording.
    assert suggested.origin == "owner"
    assert set(playthrough_order(db, suggested.id)) == {*order[:2], order[3]}

    undo(db, second.event_id)
    assert set(playthrough_order(db, suggested.id)) == set(order[:2])


def test_undoing_an_older_addition_leaves_a_recording_that_was_added_again(library: Library):
    db = library.db
    names = ("Run A/take 1", "Run A/take 2", "take 3")
    files = [library.file(f"2024/Moon Ink/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    suggested = db.scalars(select(Playthrough)).one()
    first = add_to_playthrough(db, suggested.id, [order[2]], move=False, actor=OWNER)
    undo(db, part_about(library, first.event_id, order[2]))
    add_to_playthrough(db, suggested.id, [order[2]], move=False, actor=OWNER)

    undo(db, first.event_id)

    assert suggested.origin == "owner"
    assert set(playthrough_order(db, suggested.id)) == set(order)


def test_an_addition_can_be_undone_after_a_newer_order_was_undone(library: Library):
    """The places are those of the addition again, so nothing newer is in the way."""
    db = library.db
    names = ("Run A/take 1", "Run A/take 2", "take 3")
    files = [library.file(f"2024/Moon Ink/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    suggested = db.scalars(select(Playthrough)).one()
    added = add_to_playthrough(db, suggested.id, [order[2]], move=False, actor=OWNER)
    undo(db, organise(library, suggested, (order[2], order[1], order[0])))

    undo(db, added.event_id)

    assert suggested.origin == "suggested"
    assert playthrough_order(db, suggested.id) == order[:2]


def test_a_recording_brings_its_suggested_playthrough_back_with_it(library: Library):
    """One line of taking it apart. The other recording follows with the rest of the decision."""
    db = library.db
    files = [library.file(f"2024/Moon Ink/Run A/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    first, second = (library.recording(entry).id for entry in files)
    mine, _ = group(library, "Mine", "Moon Ink", *files)
    whole = take_apart(library, mine)

    assert not_back(db, part_about(library, whole, first)) == 0
    assert playthrough_order(db, mine.id) == [first]

    assert not_back(db, whole) == 0
    assert playthrough_order(db, mine.id) == [first, second]


def test_a_suggested_place_does_not_come_back_while_its_playthrough_is_out_of_use(library: Library):
    db = library.db
    files = [library.file(f"2024/Moon Ink/Run A/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    first, second = (library.recording(entry).id for entry in files)
    suggested = db.scalars(select(Playthrough)).one()
    taken_out = save_organisation(
        db,
        suggested.game_id,
        revision=organisation_revision(db, suggested.game_id),
        playthroughs=(),
        removed_ids=(),
        ungrouped_ids=(first,),
        actor=OWNER,
    )
    removed = take_apart(library, suggested)

    assert not_back(db, taken_out.event_id) == 1

    undo(db, removed)
    assert playthrough_order(db, suggested.id) == [second]


@pytest.mark.parametrize("later", ["no game", "moved", "taken apart"])
def test_a_recording_that_does_not_return_to_its_suggestion_is_counted(library: Library, later: str):
    """The correction took it out of a suggestion, which is not a decision about its place."""
    db = library.db
    files = [library.file(f"2024/Moon Ink/Run A/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    recording = library.recording(files[0])
    suggested = db.scalars(select(Playthrough)).one()
    target = CorrectionTarget("recording", (recording.id,))
    corrected = correct_game(db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    assert recording.playthrough_id is None

    if later == "no game":
        correct_game(db, target, GameChoice(), actor=OWNER)
    elif later == "moved":
        mine, _ = group(library, "Mine", "Paper Summit", files[0])
    else:
        take_apart(library, suggested)

    assert not_back(db, corrected.event_id) == 1

    if later == "moved":
        assert playthrough_order(db, mine.id) == [recording.id]
        assert mine.game_id == library.game("Moon Ink").id


def test_history_tells_which_recordings_are_back_in_a_suggested_playthrough(library: Library):
    """A later decision took another recording out of the same one. That is not a newer answer."""
    db = library.db
    files = [library.file(f"2024/Moon Ink/Run A/take {number}.mp4", seconds=60) for number in (1, 2, 3)]
    library.refresh()
    first, second = (library.recording(entry).id for entry in files[:2])
    suggested = db.scalars(select(Playthrough)).one()
    both = CorrectionTarget("recording", (first, second))
    older = correct_game(db, both, GameChoice(new_title="Paper Summit"), actor=OWNER)
    third = CorrectionTarget("recording", (library.recording(files[2]).id,))
    newer = correct_game(db, third, GameChoice(new_title="Paper Summit 2"), actor=OWNER)
    correct_game(db, CorrectionTarget("recording", (second,)), GameChoice(), actor=OWNER)

    for decision, returned, text in (
        (older, [first], "Undone: 2 recordings left “Run A”. 1 of 2 came back."),
        (newer, [library.recording(files[2]).id], "Undone: “take 3.mp4” left “Run A”."),
    ):
        undone = undo(db, decision.event_id)
        part = db.scalars(
            select(ActivityEvent).where(
                ActivityEvent.parent_event_id == undone.id, ActivityEvent.target_id == str(suggested.id)
            )
        ).one()
        assert (part.changes or {})["earlier_members"]["after"] == [str(item) for item in returned]
        assert part.summary == text


@pytest.mark.parametrize("cause", ["not a game", "nothing"])
def test_a_recording_without_a_game_does_not_return_to_a_suggestion(library: Library, cause: str):
    """It stays where the owner put it, and the history says that it is not back."""
    db = library.db
    files = [library.file(f"2024/Moon Ink/Run A/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    recording = library.recording(files[0])
    suggested = db.scalars(select(Playthrough)).one()
    mine, moved = group(library, "Mine", "Moon Ink", files[0])

    if cause == "not a game":
        correct_game(db, CorrectionTarget("recording", (recording.id,)), GameChoice(), actor=OWNER)

    assert not_back(db, moved) == (cause == "not a game")

    expected = mine if cause == "not a game" else suggested
    assert recording.playthrough_id == expected.id
    assert (mine.removed_at is None) == (cause == "not a game")


def test_an_owner_place_comes_back_without_a_game(library: Library):
    db = library.db
    takes = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in (1, 2)]
    library.refresh()
    first, second = (library.recording(entry).id for entry in takes)
    mine, _ = group(library, "Mine", "Moon Ink", *takes)
    taken_out = organise(library, mine, (first,), ungrouped=(second,))
    correct_game(db, CorrectionTarget("recording", (second,)), GameChoice(), actor=OWNER)

    assert not_back(db, taken_out) == 0
    assert playthrough_order(db, mine.id) == [first, second]


def test_a_playthrough_that_followed_its_folder_follows_back(library: Library):
    """It still holds places of the owner while it is only suggested, so no refresh moves it back."""
    db = library.db
    names = ("Run A/take 1", "take 2")
    files = [library.file(f"2024/Paper Summit/{name}.mp4", seconds=60) for name in names]
    library.file("2024/Moon Ink/take 3.mp4", seconds=60)
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    run = db.scalars(select(Playthrough)).one()
    added = add_to_playthrough(db, run.id, [order[1]], move=False, actor=OWNER)
    undo(db, part_about(library, added.event_id, run.id))
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(library.game("Moon Ink").id), actor=OWNER)
    assert run.game_id == library.game("Moon Ink").id

    assert not_back(db, corrected.event_id) == 0

    assert run.game_id == library.game("Paper Summit").id
    assert playthrough_order(db, run.id) == order


@pytest.mark.parametrize("is_placed", [False, True], ids=["suggested", "placed by the owner"])
def test_a_suggested_playthrough_holds_one_game_when_its_folder_is_corrected(
    library: Library, is_placed: bool
):
    """One recording keeps its own correction. Whoever placed it, it is not left in a playthrough of
    another game.
    """
    db = library.db
    kept, moved, loose = (
        library.file(f"2024/Paper Summit/{name}.mp4", seconds=60)
        for name in ("Run A/take 1", "Run A/take 2", "take 3")
    )
    library.refresh()
    run = db.scalars(select(Playthrough)).one()
    paper_summit = library.game("Paper Summit")

    if is_placed:
        added = add_to_playthrough(db, run.id, [library.recording(loose).id], move=False, actor=OWNER)
        undo(db, part_about(library, added.event_id, run.id))
        moved = library.file("2024/Paper Summit/Run A/take 4.mp4", seconds=60)
        library.refresh()

    order = set(playthrough_order(db, run.id))
    target = CorrectionTarget("recording", (library.recording(kept).id,))
    correct_game(db, target, GameChoice(paper_summit.id), actor=OWNER)
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(new_title="Moon Ink"), actor=OWNER)

    assert run.game_id == (paper_summit if is_placed else library.game("Moon Ink")).id
    assert playthrough_order(db, run.id) == [library.recording(kept if is_placed else moved).id]

    assert not_back(db, corrected.event_id) == 0
    assert run.game_id == paper_summit.id
    assert set(playthrough_order(db, run.id)) == order


def test_undoing_the_older_of_two_merges_takes_its_playthrough_along(library: Library):
    db = library.db
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.file("2024/Paper Summit/take 2.mp4", seconds=60)
    library.file("2024/Orchid Circuit/take 3.mp4", seconds=60)
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", entry)
    moon_ink, paper_summit = library.game("Moon Ink"), library.game("Paper Summit")
    first = merge_games(db, moon_ink.id, paper_summit.id, actor=OWNER)
    merge_games(db, paper_summit.id, library.game("Orchid Circuit").id, actor=OWNER)

    assert not_back(db, first.event_id) == 0

    assert mine.game_id == moon_ink.id
    assert playthrough_order(db, mine.id) == [library.recording(entry).id]


def test_undoing_a_correction_keeps_what_was_added_to_a_suggested_playthrough(library: Library):
    """The confirmation of a playthrough can be undone by itself. Its places are still the owner's."""
    db = library.db
    names = ("Run A/take 1", "Run A/take 2", "take 3")
    files = [library.file(f"2024/Paper Summit/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    run = db.scalars(select(Playthrough)).one()
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(new_title="Moon Ink"), actor=OWNER)
    added = add_to_playthrough(db, run.id, [order[2]], move=False, actor=OWNER)
    undo(db, part_about(library, added.event_id, run.id))
    assert run.origin == "suggested"

    undo(db, corrected.event_id)
    assert get_playthrough_detail(db, run.id).game.id == library.game("Paper Summit").id
    assert playthrough_order(db, run.id) == order

    undo(db, added.event_id)
    assert playthrough_order(db, run.id) == order[:2]


def test_a_playthrough_is_not_left_behind_in_a_game_that_goes(library: Library):
    """The places are older than the correction. The playthrough followed it because of a file that is gone
    now, so nothing would bring it back.
    """
    db = library.db
    names = ("Run A/take 1", "take 2")
    files = [library.file(f"2024/Paper Summit/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    order = [library.recording(entry).id for entry in files]
    run = db.scalars(select(Playthrough)).one()
    added = add_to_playthrough(db, run.id, [order[1]], move=False, actor=OWNER)
    undo(db, part_about(library, added.event_id, run.id))
    newcomer = library.file("2024/Paper Summit/Run A/take 3.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(new_title="Moon Ink"), actor=OWNER)
    moon_ink = library.game("Moon Ink")
    assert run.game_id == moon_ink.id
    newcomer.presence = "missing"

    assert not_back(db, corrected.event_id) == 0

    assert moon_ink.removed_at is not None
    assert get_playthrough_detail(db, run.id).game.id == library.game("Paper Summit").id
    assert set(order) <= set(playthrough_order(db, run.id))


def test_a_merge_can_be_undone_after_a_suggestion_out_of_use_followed_its_folder(library: Library):
    """Nobody decided about its game, so there is no newer change to undo first."""
    db = library.db
    entry = library.file("2024/Paper Summit/Run A/take 1.mp4", seconds=60)
    library.file("2024/Moon Ink/take 2.mp4", seconds=60)
    library.refresh()
    run = db.scalars(select(Playthrough)).one()
    paper_summit = library.game("Paper Summit")
    removed = take_apart(library, run)
    merged = merge_games(db, paper_summit.id, library.game("Moon Ink").id, actor=OWNER)
    _, grouped = group(library, "Mine", "Moon Ink", entry)
    target = CorrectionTarget("folder", (library.folder("2024/Paper Summit").id,))
    corrected = correct_game(db, target, GameChoice(new_title="Glass Harbour"), actor=OWNER)
    assert run.game_id == library.game("Glass Harbour").id

    for event_id in (corrected.event_id, grouped, merged.event_id, removed):
        undo(db, event_id)

    assert run.game_id == paper_summit.id
    assert playthrough_order(db, run.id) == [library.recording(entry).id]


def test_undoing_a_merge_does_not_bring_a_playthrough_back_to_a_removed_game(library: Library):
    """The game was only made for a correction, and that was undone while it was part of another game."""
    db = library.db
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.refresh()
    recording = library.recording(entry)
    target = CorrectionTarget("recording", (recording.id,))
    corrected = correct_game(db, target, GameChoice(new_title="Glass Harbour"), actor=OWNER)
    mine, _ = group(library, "Mine", "Glass Harbour", entry)
    made, moon_ink = library.game("Glass Harbour"), library.game("Moon Ink")
    merged = merge_games(db, made.id, moon_ink.id, actor=OWNER)
    undo(db, corrected.event_id)

    undo(db, merged.event_id)

    assert get_playthrough_detail(db, mine.id).game.id == moon_ink.id
    assert playthrough_order(db, mine.id) == [recording.id]


def test_a_playthrough_does_not_come_back_in_a_removed_game(library: Library):
    db = library.db
    entry = library.file("take 1.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("recording", (library.recording(entry).id,))
    corrected = correct_game(db, target, GameChoice(new_title="Glass Harbour"), actor=OWNER)
    mine, _ = group(library, "Mine", "Glass Harbour", entry)
    removed = take_apart(library, mine)
    undo(db, corrected.event_id)
    assert library.recording(entry).game_id is None

    assert not_back(db, removed) == 1

    assert mine.removed_at is not None
    assert library.recording(entry).playthrough_id is None


def test_a_playthrough_of_a_removed_game_is_not_found(library: Library):
    entry = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    library.refresh()
    mine, _ = group(library, "Mine", "Moon Ink", entry)
    library.game("Moon Ink").removed_at = mine.created_at
    library.db.flush()

    with pytest.raises(NotFound):
        get_playthrough_detail(library.db, mine.id)


# ---------------------------------------------------------------- copies


def test_copies_in_a_renamed_folder_keep_their_playthrough(library: Library, chain: dict[str, Entry]):
    db = library.db
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None
    copy_id = library.recording(middle).id
    mine, _ = group(library, "Mine", "Moon Ink", middle)
    inside = [library.folder("2024/Moon Ink/Small"), library.folder("2024/Moon Ink/Small/Tiny")]
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *inside, *chain.values())
    library.refresh()

    accepted = accept(library, far, middle)
    assert playthrough_order(db, mine.id) == [library.recording(far).id]

    undo(db, accepted)
    assert playthrough_order(db, mine.id) == [copy_id]

    accept(library, far, middle)
    separate(db, middle.content_id)
    assert playthrough_order(db, mine.id) == [copy_id]


def test_the_place_an_original_got_from_its_copy_is_as_old_as_that_of_the_copy(
    library: Library, chain: dict[str, Entry]
):
    db = library.db
    far, middle = chain["far"], chain["middle"]
    mine, _ = group(library, "Mine", "Moon Ink", middle)
    inside = [library.folder("2024/Moon Ink/Small"), library.folder("2024/Moon Ink/Small/Tiny")]
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *inside, *chain.values())
    library.refresh()
    renamed, original = library.game("Moon Ink Remastered"), library.game("Moon Ink")
    merged = merge_games(db, renamed.id, original.id, actor=OWNER)
    accept(library, far, middle)
    assert playthrough_order(db, mine.id) == [library.recording(far).id]

    undo(db, merged.event_id)

    assert library.recording_title(far) == "Moon Ink Remastered"
    assert playthrough_order(db, mine.id) == [library.recording(far).id]


def test_one_acceptance_that_moved_an_original_twice_is_undone_whole(library: Library):
    db = library.db
    original = library.file("2024/Moon Ink/take 1.mp4", seconds=600)
    copies = [library.file(f"2024/Moon Ink/{name}/take 1.mp4", seconds=600) for name in ("Small", "Tiny")]
    library.refresh()
    pairs = [candidate_id(library, original, copy) for copy in copies]
    playthroughs = [
        group(library, title, "Moon Ink", copy)[0] for title, copy in zip("AB", copies, strict=True)
    ]
    own_ids = [library.recording(copy).id for copy in copies]
    saved = accept_pairs(db, [AcceptedPair(pairs[0]), AcceptedPair(pairs[1], playthroughs[1].id)])
    assert playthrough_order(db, playthroughs[1].id) == [library.recording(original).id]

    undo(db, saved.event_id)

    assert [playthrough_order(db, item.id) for item in playthroughs] == [[own_ids[0]], [own_ids[1]]]
    assert library.recording(original).playthrough_id is None


def test_a_copy_counts_as_back_when_its_original_is_there(library: Library, chain: dict[str, Entry]):
    """The original shows both files, so the owner finds nothing missing."""
    db = library.db
    far, middle = chain["far"], chain["middle"]
    mine, _ = group(library, "Mine", "Moon Ink", far, middle)
    original_id, copy_id = library.recording(far).id, library.recording(middle).id
    taken_out = organise(library, mine, (original_id,), ungrouped=(copy_id,))
    accept(library, far, middle)

    assert not_back(db, taken_out) == 0
    assert playthrough_order(db, mine.id) == [original_id]


def test_a_recording_that_became_a_copy_since_does_not_go_back(library: Library, chain: dict[str, Entry]):
    """The owner sees the original, and that one would stay where it is."""
    db = library.db
    far, middle, near = chain["far"], chain["middle"], chain["near"]
    assert middle.content_id is not None
    copy_id = library.recording(middle).id
    group(library, "Old", "Moon Ink", middle)
    new, _ = group(library, "New", "Moon Ink", near)
    moved = add_to_playthrough(db, new.id, [copy_id], move=True, actor=OWNER)
    accept(library, far, middle)
    shown = playthrough_order(db, new.id)

    assert not_back(db, moved.event_id) == 1
    assert playthrough_order(db, new.id) == shown

    separate(db, middle.content_id)
    assert copy_id in playthrough_order(db, new.id)


@pytest.mark.parametrize("original_was_placed", [False, True])
def test_undoing_a_separation_keeps_the_place_that_the_copy_got_since(
    library: Library, chain: dict[str, Entry], original_was_placed: bool
):
    """The two are one recording again, and that is shown where the owner put the copy."""
    db = library.db
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None

    if original_was_placed:
        group(library, "Old", "Moon Ink", far)

    accept(library, far, middle)
    separated = separate(db, middle.content_id)
    mine, _ = group(library, "Mine", "Moon Ink", middle)

    # The original left “Old”, where it was before the separation as well.
    assert not_back(db, separated.event_id) == original_was_placed

    shown = library.recording(far)
    assert library.recording(middle).id == shown.id
    assert playthrough_order(db, mine.id) == [shown.id]

    # Separated again, the original gives it back.
    copy_id = separate(db, middle.content_id) and library.recording(middle).id
    assert playthrough_order(db, mine.id) == [copy_id]


def test_a_joined_recording_keeps_its_own_place_when_both_got_another_since(
    library: Library, chain: dict[str, Entry]
):
    """One recording cannot be in two playthroughs. That does not stop the undo: the copy is counted."""
    db = library.db
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None
    accept(library, far, middle)
    separated = separate(db, middle.content_id)
    copy_id = library.recording(middle).id
    mine, _ = group(library, "Mine", "Moon Ink", middle)
    other, _ = group(library, "Other", "Moon Ink", far)

    undone = undo(db, separated.event_id)

    assert recordings_not_back(undone) == 1
    assert "1 recording is not back" in undone.summary
    assert library.recording(middle) is library.recording(far)
    assert playthrough_order(db, other.id) == [library.recording(far).id]
    assert (playthrough_order(db, mine.id), mine.removed_at) == ([], None)

    # Its place is not lost: separated again, it has that back.
    separate(db, middle.content_id)
    assert playthrough_order(db, mine.id) == [copy_id]
    assert playthrough_order(db, other.id) == [library.recording(far).id]


@pytest.mark.parametrize("answer", ["title", "date"])
def test_a_separation_is_not_undone_when_that_hides_a_later_answer(
    library: Library, chain: dict[str, Entry], answer: str
):
    db = library.db
    middle = chain["middle"]
    assert middle.content_id is not None
    accept(library, chain["far"], middle)
    separated = separate(db, middle.content_id)
    recording = library.recording(middle)

    if answer == "title":
        later = rename_recording(db, recording.id, "Last evening", actor=OWNER)
    else:
        later = set_recording_date(db, recording.id, OWN_DATE, "day", actor=OWNER)

    assert refused_undo(db, separated.event_id) == "undo_changed_since"
    assert library.recording(middle) is recording

    undo(db, later.event_id)
    undo(db, separated.event_id)
    assert library.recording(middle) is library.recording(chain["far"])


@pytest.mark.parametrize(
    ("separated_pair", "later_pair"),
    [(("far", "middle"), ("middle", "near")), (("middle", "near"), ("far", "middle"))],
    ids=["the copy got a copy", "the original became a copy"],
)
def test_a_separation_is_not_undone_when_another_file_was_joined_since(
    library: Library,
    chain: dict[str, Entry],
    separated_pair: tuple[str, str],
    later_pair: tuple[str, str],
):
    """Following the advice, separating the later pair first, makes it possible."""
    db = library.db
    original, copy = (chain[name] for name in separated_pair)
    later_original, later_copy = (chain[name] for name in later_pair)
    assert copy.content_id is not None and later_copy.content_id is not None
    accept(library, original, copy)
    separated = separate(db, copy.content_id)
    accept(library, later_original, later_copy)

    assert refused_undo(db, separated.event_id) == "undo_changed_since"
    assert library.recording(later_copy).id == library.recording(later_original).id

    separate(db, later_copy.content_id)
    undo(db, separated.event_id)
    assert library.recording(copy).id == library.recording(original).id


def test_a_copy_does_not_come_back_in_a_playthrough_that_was_taken_apart(
    library: Library, chain: dict[str, Entry]
):
    db = library.db
    far, middle = chain["far"], chain["middle"]
    mine, _ = group(library, "Mine", "Moon Ink", far, middle)
    accepted = accept(library, far, middle)
    removed = take_apart(library, mine)

    assert not_back(db, accepted) == 1
    assert library.recording(far).id != library.recording(middle).id
    assert library.recording(middle).playthrough_id is None

    undo(db, removed)
    assert playthrough_order(db, mine.id) == [library.recording(far).id]


def test_a_separated_copy_has_no_place_when_its_playthrough_was_taken_apart(
    library: Library, chain: dict[str, Entry]
):
    db = library.db
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None
    mine, _ = group(library, "Mine", "Moon Ink", far, middle)
    accept(library, far, middle)
    take_apart(library, mine)

    separated = separate(db, middle.content_id)
    assert library.recording(middle).playthrough_id is None

    undo(db, separated.event_id)
    assert library.recording(middle).id == library.recording(far).id


def test_separating_a_copy_after_a_rename_keeps_its_place(library: Library, chain: dict[str, Entry]):
    db = library.db
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None
    copy_id = library.recording(middle).id
    mine, _ = group(library, "Mine", "Moon Ink", middle)
    accept(library, far, middle)
    inside = [library.folder("2024/Moon Ink/Small"), library.folder("2024/Moon Ink/Small/Tiny")]
    rename_folder(library, "2024/Moon Ink", "Moon Ink Remastered", *inside, *chain.values())

    separated = separate(db, middle.content_id)
    assert separated.left_playthroughs == []
    assert playthrough_order(db, mine.id) == [copy_id]


def test_undoing_a_separation_brings_the_confirmed_shift_back(library: Library, chain: dict[str, Entry]):
    copy = chain["middle"]
    assert copy.content_id is not None
    accept(library, chain["far"], copy)
    confirm_alignment(library.db, copy.content_id, 250)
    saved = separate(library.db, copy.content_id)

    undo(library.db, saved.event_id)

    found = rendition(library, copy)
    assert found.recording_id == library.recording(chain["far"]).id
    assert (found.alignment, found.offset_ms) == ("verified", 250)
    assert (found.evidence or {})["checked_by"] == "owner"


def test_undoing_a_separation_checks_a_copy_that_had_no_result(library: Library, chain: dict[str, Entry]):
    copy = chain["middle"]
    assert copy.content_id is not None
    accept(library, chain["far"], copy)
    saved = separate(library.db, copy.content_id)

    for job in library.db.scalars(select(Job).where(Job.kind == ALIGNMENT_JOB)):
        library.db.delete(job)

    undo(library.db, saved.event_id)

    assert checks_queued(library) == {str(copy.content_id)}


def test_a_copy_that_moves_along_is_checked_again_and_undo_keeps_its_shift(
    library: Library, chain: dict[str, Entry]
):
    middle, near = chain["middle"], chain["near"]
    assert near.content_id is not None
    accept(library, middle, near)
    confirm_alignment(library.db, near.content_id, 40)
    event_id = accept(library, chain["far"], middle)

    assert len({library.recording(entry).id for entry in chain.values()}) == 1
    assert rendition(library, near).alignment == "unverified"
    assert checks_queued(library) == {str(middle.content_id), str(near.content_id)}

    undo(library.db, event_id)

    assert library.recording(near).id == library.recording(middle).id != library.recording(chain["far"]).id
    assert (rendition(library, near).alignment, rendition(library, near).offset_ms) == ("verified", 40)


def test_separating_the_middle_version_takes_its_own_copy_along(library: Library, chain: dict[str, Entry]):
    far, middle, near = chain["far"], chain["middle"], chain["near"]
    assert middle.content_id is not None and near.content_id is not None
    accept(library, middle, near)
    confirm_alignment(library.db, near.content_id, 40)
    accept(library, far, middle)

    separated = separate(library.db, middle.content_id)

    assert library.recording(near).id == library.recording(middle).id != library.recording(far).id
    assert (rendition(library, near).alignment, rendition(library, near).offset_ms) == ("verified", 40)
    assert library.pairs("accepted") == {(middle.relative_path, near.relative_path)}
    assert library.pairs("rejected") == {(far.relative_path, middle.relative_path)}

    undo(library.db, separated.event_id)
    assert len({library.recording(entry).id for entry in chain.values()}) == 1


def test_a_copy_of_a_copy_goes_along_whatever_was_accepted_first(library: Library, chain: dict[str, Entry]):
    far, middle, near = chain["far"], chain["middle"], chain["near"]
    assert middle.content_id is not None
    own_recording = library.recording(near)
    accept(library, far, middle)
    accept(library, middle, near)

    separate(library.db, middle.content_id)

    assert library.recording(near).id == library.recording(middle).id != library.recording(far).id
    assert own_recording.merged_into_id == library.recording(middle).id


@pytest.mark.parametrize("inner_first", [True, False])
def test_a_chain_accepted_at_once_is_undone_at_once(
    library: Library, chain: dict[str, Entry], inner_first: bool
):
    db = library.db
    before = {name: library.recording(entry).id for name, entry in chain.items()}
    library.recording(chain["near"]).title = "Boss fight"
    db.flush()
    pairs = [
        AcceptedPair(candidate_id(library, chain["middle"], chain["near"])),
        AcceptedPair(candidate_id(library, chain["far"], chain["middle"])),
    ]
    saved = accept_pairs(db, pairs if inner_first else pairs[::-1])
    assert {library.recording(entry).id for entry in chain.values()} == {before["far"]}
    assert library.recording(chain["far"]).title == "Boss fight"

    undo(db, saved.event_id)

    assert {name: library.recording(entry).id for name, entry in chain.items()} == before
    assert library.recording(chain["far"]).title is None
    assert len(library.pairs()) == 2


def test_separating_takes_back_what_the_original_got(library: Library, chain: dict[str, Entry]):
    db = library.db
    far, middle, near = chain["far"], chain["middle"], chain["near"]
    assert near.content_id is not None
    theirs = library.recording(near)
    theirs.title = "Boss fight"
    set_recording_date(db, theirs.id, OWN_DATE, "day", actor=OWNER)
    mine, _ = group(library, "Mine", "Moon Ink", near)
    accept(library, middle, near)
    accept(library, far, middle)
    shown = library.recording(far)
    assert (shown.title, shown.recorded_local, shown.playthrough_id) == ("Boss fight", OWN_DATE, mine.id)

    separate(db, near.content_id)

    for recording in (shown, db.get_one(Recording, rendition(library, middle).home_recording_id)):
        assert (recording.title, recording.playthrough_id) == (None, None)
        assert recording.recorded_origin != "owner"

    assert (theirs.title, theirs.recorded_local) == ("Boss fight", OWN_DATE)
    assert playthrough_order(db, mine.id) == [theirs.id]


def test_separating_keeps_a_title_the_owner_changed_since(library: Library, chain: dict[str, Entry]):
    far, middle = chain["far"], chain["middle"]
    assert middle.content_id is not None
    library.recording(middle).title = "Boss fight"
    accept(library, far, middle)
    library.recording(far).title = "Last evening"

    separate(library.db, middle.content_id)

    assert library.recording(far).title == "Last evening"
