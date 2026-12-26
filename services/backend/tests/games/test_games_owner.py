"""Playthroughs, dates, copies and links: what the owner decides, and taking it back."""

from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.core import clock
from runback.core.errors import Conflict
from runback.games.companions import LinkTarget, add_link, decide_link
from runback.games.decisions import CorrectionTarget, GameChoice, ReviewItem, correct_game, review_recordings
from runback.games.models import CompanionLink, Playthrough, Rendition
from runback.games.pairs import AcceptedPair, accept_pairs, confirm_alignment, reject_pairs, separate
from runback.games.playthroughs import (
    PlaythroughPlan,
    add_to_playthrough,
    clear_recording_date,
    organisation_revision,
    save_organisation,
    set_recording_date,
)
from runback.games.reading import (
    get_playthrough_detail,
    list_new_recordings,
    list_playthroughs,
    playthrough_order,
)
from runback.games.totals import recorded_time_by_game
from runback.sources.models import Entry
from tests.games.library import Library, undo

DATE_IN_NAME = datetime(2024, 12, 30, 20)
OWN_DATE = datetime(2023, 5, 6)


@pytest.fixture
def takes(library: Library) -> dict[str, Entry]:
    files = {
        name: library.file(path, seconds=600)
        for name, path in {
            "first": "2024/Moon Ink/2024-12-30 20-00-00.mp4",
            "second": "2024/Moon Ink/2024-12-31 23-30-00.mp4",
            "third": "2025/Moon Ink/2025-01-02 19-00-00.mp4",
            "undated": "Moon Ink/take 4.mp4",
            "copy": "2024/Moon Ink/Small/2024-12-30 20-00-00.mp4",
        }.items()
    }
    library.refresh()

    return files


def ids(library: Library, takes: dict[str, Entry], *names: str) -> tuple[UUID, ...]:
    return tuple(library.recording(takes[name]).id for name in names)


def organise(library: Library, *plans: PlaythroughPlan, removed: tuple[UUID, ...] = ()):
    game = library.game("Moon Ink")

    return save_organisation(
        library.db,
        game.id,
        revision=organisation_revision(library.db, game.id),
        playthroughs=plans,
        removed_ids=removed,
        ungrouped_ids=(),
        actor=OWNER,
    )


def playthrough_named(db: Session, title: str) -> Playthrough:
    return db.scalars(
        select(Playthrough).where(Playthrough.title == title, Playthrough.removed_at.is_(None))
    ).one()


# ---------------------------------------------------------------- playthroughs


def test_a_playthrough_goes_on_after_new_year_and_leaves_gaps_out(library: Library, takes: dict[str, Entry]):
    organise(library, PlaythroughPlan(None, "Winter", ids(library, takes, "first", "second", "third")))
    detail = get_playthrough_detail(library.db, playthrough_named(library.db, "Winter").id)
    gaps = [step.gap_before for step in detail.recordings]

    assert detail.recorded_time.total_ms == 3 * 600_000
    assert gaps[0] is None
    assert gaps[2] is not None
    assert (gaps[2].days, gaps[2].ms) == (2, (43 * 60 + 20) * 60_000)


def test_the_order_is_the_owners(library: Library, takes: dict[str, Entry]):
    order = ids(library, takes, "third", "first")
    organise(library, PlaythroughPlan(None, "Winter", order))
    library.refresh()

    assert playthrough_order(library.db, playthrough_named(library.db, "Winter").id) == list(order)


def test_one_save_is_one_event_and_undo_takes_all_of_it_back(library: Library, takes: dict[str, Entry]):
    db = library.db
    organise(library, PlaythroughPlan(None, "Winter", ids(library, takes, "first", "second")))
    winter = playthrough_named(db, "Winter")
    saved = organise(
        library,
        PlaythroughPlan(winter.id, "Long winter", ids(library, takes, "second", "first", "third")),
    )
    parts = db.scalar(select(func.count()).where(ActivityEvent.parent_event_id == saved.event_id))
    assert parts == 4

    undo(db, saved.event_id)

    assert winter.title == "Winter"
    assert playthrough_order(db, winter.id) == list(ids(library, takes, "first", "second"))


def test_a_save_on_top_of_a_newer_one_is_refused(library: Library, takes: dict[str, Entry]):
    game = library.game("Moon Ink")
    old = organisation_revision(library.db, game.id)
    organise(library, PlaythroughPlan(None, "Winter", ids(library, takes, "first")))

    with pytest.raises(Conflict) as error:
        save_organisation(
            library.db, game.id, revision=old, playthroughs=[], removed_ids=[], ungrouped_ids=[], actor=OWNER
        )

    assert error.value.code == "organisation_changed"


def test_moving_to_another_playthrough_needs_a_yes(library: Library, takes: dict[str, Entry]):
    db = library.db
    (first,) = ids(library, takes, "first")
    organise(library, PlaythroughPlan(None, "X", (first,)), PlaythroughPlan(None, "Y", ()))
    target = playthrough_named(db, "Y")

    with pytest.raises(Conflict, match="“X”"):
        add_to_playthrough(db, target.id, [first], move=False, actor=OWNER)

    saved = add_to_playthrough(db, target.id, [first], move=True, actor=OWNER)
    assert playthrough_order(db, target.id) == [first]

    undo(db, saved.event_id)
    assert playthrough_order(db, playthrough_named(db, "X").id) == [first]


def test_a_recording_that_gets_another_game_leaves_the_playthrough_openly(
    library: Library, takes: dict[str, Entry]
):
    (first,) = ids(library, takes, "first")
    organise(library, PlaythroughPlan(None, "X", (first,)))
    target = CorrectionTarget("recording", (first,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    assert saved.left_playthroughs == [first]

    undo(library.db, saved.event_id)
    assert playthrough_order(library.db, playthrough_named(library.db, "X").id) == [first]


def test_a_recording_added_to_a_suggested_playthrough_comes_last(library: Library):
    db = library.db
    names = (
        "Run A/2024-05-01 10-00-00",
        "Run A/2024-05-02 10-00-00",
        "Run A/2023-12-31 20-00-00",
        "2024-01-01 10-00-00",
    )
    # The third has no date: its name contradicts the year folder.
    files = [library.file(f"2024/Moon Ink/{name}.mp4", seconds=60) for name in names]
    library.refresh()
    (suggested,) = list_playthroughs(db, library.game("Moon Ink").id)
    shown = playthrough_order(db, suggested.id)
    added = library.recording(files[-1]).id
    assert shown == [library.recording(entry).id for entry in files[:-1]]

    saved = add_to_playthrough(db, suggested.id, [added], move=False, actor=OWNER)
    assert playthrough_order(db, suggested.id) == [*shown, added]

    undo(db, saved.event_id)
    assert playthrough_order(db, suggested.id) == shown


def test_a_run_folder_the_owner_took_apart_is_not_suggested_again(library: Library):
    library.file("2024/Moon Ink/Run A/take 1.mp4", seconds=60)
    library.refresh()
    game_id = library.game("Moon Ink").id
    (suggested,) = list_playthroughs(library.db, game_id)
    organise(library, removed=(suggested.id,))
    library.file("2024/Moon Ink/Run A/take 2.mp4", seconds=60)
    library.refresh()

    assert list_playthroughs(library.db, game_id) == []


# ---------------------------------------------------------------- dates


def test_the_owners_date_wins_until_it_is_removed(library: Library, takes: dict[str, Entry]):
    recording = library.recording(takes["first"])
    set_recording_date(library.db, recording.id, datetime(2023, 5, 6, 7, 8, 9), "day", actor=OWNER)
    library.refresh()
    assert (recording.recorded_local, recording.recorded_origin) == (OWN_DATE, "owner")

    clear_recording_date(library.db, recording.id, actor=OWNER)
    assert (recording.recorded_local, recording.recorded_origin) == (DATE_IN_NAME, "file_name")


def test_a_date_left_unknown_by_the_owner_stays_unknown(library: Library, takes: dict[str, Entry]):
    recording = library.recording(takes["first"])
    set_recording_date(library.db, recording.id, None, None, actor=OWNER)
    library.refresh()

    assert (recording.recorded_local, recording.recorded_origin) == (None, "owner")


# ---------------------------------------------------------------- copies


def test_an_accepted_copy_can_be_separated_and_is_not_suggested_again(
    library: Library, takes: dict[str, Entry]
):
    original, copy = ids(library, takes, "first", "copy")
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    assert ids(library, takes, "first", "copy") == (original, original)

    assert takes["copy"].content_id is not None
    separate(library.db, takes["copy"].content_id)
    library.refresh()

    assert ids(library, takes, "first", "copy") == (original, copy)
    assert library.pairs() == set()


def test_undoing_an_accepted_copy_brings_the_question_back(library: Library, takes: dict[str, Entry]):
    before = ids(library, takes, "first", "copy")
    saved = accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    # The check in the background does not stand in the way of undo.
    rendition = library.db.scalars(
        select(Rendition).where(Rendition.content_id == takes["copy"].content_id)
    ).one()
    rendition.alignment, rendition.offset_ms = "verified", 40

    undo(library.db, saved.event_id)

    assert ids(library, takes, "first", "copy") == before
    assert (rendition.alignment, rendition.offset_ms, rendition.role) == ("verified", 0, "original")
    assert len(library.pairs()) == 1


def test_a_refused_copy_is_not_suggested_again(library: Library, takes: dict[str, Entry]):
    reject_pairs(library.db, library.candidate_ids())
    library.refresh()

    assert library.pairs() == set()


def test_a_pair_in_two_playthroughs_needs_a_choice(library: Library, takes: dict[str, Entry]):
    db = library.db
    first, copy = ids(library, takes, "first", "copy")
    organise(library, PlaythroughPlan(None, "X", (first,)), PlaythroughPlan(None, "Y", (copy,)))
    (candidate_id,) = library.candidate_ids()

    # A refused request is rolled back as a whole.
    with pytest.raises(Conflict) as error, db.begin_nested():
        accept_pairs(db, [AcceptedPair(candidate_id)])

    assert error.value.code == "choose_playthrough"
    assert ids(library, takes, "first", "copy") == (first, copy)

    kept = playthrough_named(db, "Y")
    saved = accept_pairs(db, [AcceptedPair(candidate_id, kept.id)])
    assert playthrough_order(db, kept.id) == [first]

    undo(db, saved.event_id)
    assert playthrough_order(db, playthrough_named(db, "X").id) == [first]
    assert playthrough_order(db, kept.id) == [copy]


def test_versions_that_do_not_match_count_as_two(library: Library, takes: dict[str, Entry]):
    db = library.db
    game_id = library.game("Moon Ink").id
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    assert recorded_time_by_game(db)[game_id].total_ms == 4 * 600_000

    rendition = db.scalars(select(Rendition).where(Rendition.content_id == takes["copy"].content_id)).one()
    rendition.alignment = "rejected"
    db.flush()
    time = recorded_time_by_game(db)[game_id]
    assert (time.total_ms, time.maybe_twice_ms) == (5 * 600_000, 600_000)

    assert takes["copy"].content_id is not None
    confirm_alignment(db, takes["copy"].content_id, 250)
    assert recorded_time_by_game(db)[game_id].total_ms == 4 * 600_000


def test_hidden_files_count_and_their_share_is_known(library: Library, takes: dict[str, Entry]):
    takes["third"].hidden_at = clock.now()
    library.refresh()
    time = recorded_time_by_game(library.db)[library.game("Moon Ink").id]

    assert (time.total_ms, time.hidden_ms) == (5 * 600_000, 600_000)


def test_exact_duplicates_are_one_recording(library: Library, takes: dict[str, Entry]):
    twin = library.file("2024/Moon Ink/Again/2024-12-31 23-30-00.mp4", bytes_of=takes["second"])
    library.refresh()

    assert library.recording(twin).id == library.recording(takes["second"]).id
    assert recorded_time_by_game(library.db)[library.game("Moon Ink").id].total_ms == 5 * 600_000


def test_a_file_of_unknown_length_is_not_paired(library: Library):
    library.file("2024/Moon Ink/take 1.mp4")
    library.file("2024/Moon Ink/Small/take 1.mp4", seconds=60)
    library.refresh()

    assert library.pairs() == set()


# ---------------------------------------------------------------- new recordings


def test_new_recordings_are_confirmed_or_corrected_together(library: Library, takes: dict[str, Entry]):
    db = library.db
    first, second, third = ids(library, takes, "first", "second", "third")
    saved = review_recordings(
        db,
        [
            ReviewItem(first),
            ReviewItem(second, GameChoice(new_title="Paper Summit")),
            ReviewItem(third, GameChoice(new_title="Paper Summit")),
        ],
        actor=OWNER,
    )
    left, _, total = list_new_recordings(db, cursor=None, limit=50)

    assert total == 2
    assert {item.id for item in left} == set(ids(library, takes, "undated", "copy"))
    assert library.recording(takes["first"]).game_origin == "owner"
    assert library.title(takes["third"]) == "Paper Summit"

    undo(db, saved.event_id)
    assert list_new_recordings(db, cursor=None, limit=50)[2] == 5
    assert library.title(takes["third"]) == "Moon Ink"


# ---------------------------------------------------------------- companion links


def test_a_suggested_link_waits_and_a_refused_one_stays_away(library: Library):
    db = library.db
    library.file("2024/Moon Ink/Run A/take 1.mp4", seconds=60)
    picture = library.file("2024/Moon Ink/Run A/Images/map.png")
    library.refresh()
    link = db.scalars(select(CompanionLink)).one()
    assert (link.entry_id, link.state, link.origin) == (picture.id, "suggested", "suggested")

    decide_link(db, link.id, accept=False)
    picture.name, picture.relative_path = "plan.png", "2024/Moon Ink/Run A/Images/plan.png"
    library.refresh()

    assert db.scalars(select(CompanionLink.state)).all() == ["rejected"]


def test_an_owner_link_follows_a_recording_that_becomes_a_copy(library: Library, takes: dict[str, Entry]):
    from runback.games.reading import get_recording

    guide = library.file("2024/Moon Ink/guide.pdf")
    first, copy = ids(library, takes, "first", "copy")
    add_link(library.db, guide.id, LinkTarget("recording", copy))
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])

    (link,) = get_recording(library.db, copy).companions
    assert (link.target_id, link.origin, link.state) == (first, "owner", "accepted")
